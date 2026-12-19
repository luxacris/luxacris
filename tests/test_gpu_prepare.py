# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Preparing this GPU on the first launch (design 11.22): what triggers the screen (gpu_prepare's
fingerprint and record), what it prepares (plan), its progress, the screen's state machine
(prepare_screen.Preparation, with fake warm-up lanes), the overlay, and the local player's use of
them. No mpv here: the real compile runs in test_prepare_mpv.py (LUXACRIS_INTEGRATION=1) and the
screen on a hidden desktop in test_prepare_desktop.py (LUXACRIS_HIDDEN_DESKTOP_TESTS=1)."""
import json
import time
import types
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import QFont, QKeyEvent, QResizeEvent
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget


from luxacris import design_tokens as T
from luxacris import gpu_api, gpu_prepare, prepare_screen, shader_warmup
from luxacris.gpu_prepare import Context, Item, Progress, Record, fingerprint, plan
from dataclasses import replace

ADAPTER = ('Example GPU', 0x1234, 0x5678, '1.0.0.1')
COMPILER = '10.0.26100.1'       # the shader compiler's version the local player's tests read (gpu_api.shader_compiler)
FP = fingerprint('vulkan', ADAPTER, 'mpv.exe:123:456')


def qapp():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- what triggers the screen
def test_the_fingerprint_names_api_gpu_driver_and_mpv_build():
    assert FP == {'api': 'vulkan', 'gpu': ['Example GPU', 0x1234, 0x5678],
                  'driver': '1.0.0.1', 'mpv': 'mpv.exe:123:456'}
    assert fingerprint('vulkan', ADAPTER, 'mpv.exe:123:456', '10.0.1.1') == FP     # Vulkan's programs do not follow it
    assert fingerprint('d3d11', ADAPTER, 'mpv.exe:123:456', '10.0.1.1') == {**FP, 'api': 'd3d11',
                                                                            'compiler': '10.0.1.1'}
    assert fingerprint('d3d11', ADAPTER, 'mpv.exe:123:456')['compiler'] == ''     # not read: still prepared
    assert fingerprint('', ADAPTER, 'mpv') is None              # the renderer is not known yet
    assert fingerprint('d3d11', None, 'mpv') is None            # nor the GPU
    assert fingerprint('d3d11', ADAPTER, '') is None            # nor the mpv build


@pytest.mark.parametrize('key, value, why', [
    ('gpu', ['NVIDIA GeForce RTX 5080', 0x10de, 0x2c02], 'gpu'),
    ('driver', '1.0.0.2', 'driver'),
    ('mpv', 'mpv.exe:124:789', 'mpv'),
    ('api', 'd3d11', 'api'),
])
def test_a_new_gpu_driver_mpv_build_or_renderer_prepares_again(tmp_path, key, value, why):
    record = Record(tmp_path)
    assert record.reason(FP) == gpu_prepare.FIRST
    record.start(FP)
    record.item('restore-sdr8-1080p')
    record.finish(gpu_prepare.DONE, objects=40, seconds=12.3)
    again = Record(tmp_path)                 # the next launch reads it back
    assert again.reason(FP, cache_objects=40) == ''
    assert again.done == {'restore-sdr8-1080p'}
    assert again.reason({**FP, key: value}) == why
    assert why in gpu_prepare.REASONS


def test_another_direct3d_shader_compiler_prepares_again(tmp_path):
    """libplacebo keys each Direct3D 11 program by the shader compiler's version (gpu_api.shader_compiler): a
    Windows update that replaces it leaves the whole cache unused, so it prepares again, as a new driver does.
    A record made before the fingerprint named it counts as made by another, and the log says it was not
    recorded (also when the version cannot be read now); Vulkan's does not follow it."""
    d3d11 = fingerprint('d3d11', ADAPTER, 'mpv.exe:123:456', '10.0.1.1')
    record = Record(tmp_path)
    record.start(d3d11)
    record.finish(gpu_prepare.DONE, objects=40)
    again = Record(tmp_path)
    assert again.reason(d3d11, cache_objects=40) == ''
    assert again.reason({**d3d11, 'compiler': '10.0.1.2'}, cache_objects=40) == 'compiler'
    assert gpu_prepare.REASONS['compiler'] == 'another Direct3D shader compiler'
    without = {key: value for key, value in d3d11.items() if key != 'compiler'}
    record.start(without)
    record.finish(gpu_prepare.DONE, objects=40)
    assert Record(tmp_path).reason(d3d11, cache_objects=40) == 'unrecorded'
    assert Record(tmp_path).reason({**d3d11, 'compiler': ''}, cache_objects=40) == 'unrecorded'
    assert gpu_prepare.REASONS['unrecorded'] == 'the Direct3D shader compiler was not recorded'
    assert gpu_prepare.changed(FP, {**FP, 'api': 'd3d11', 'compiler': '10.0.1.1'}) == 'api'   # the renderer first


def test_continued_in_the_background_does_not_show_the_screen_again(tmp_path):
    record = Record(tmp_path)
    record.start(FP)
    record.finish(gpu_prepare.BACKGROUND, objects=3)
    assert Record(tmp_path).reason(FP, cache_objects=3) == ''


def test_an_interrupted_preparation_shows_again_and_keeps_what_it_did(tmp_path):
    record = Record(tmp_path)
    record.start(FP)
    record.item('a')
    again = Record(tmp_path)
    assert again.reason(FP) == gpu_prepare.FIRST        # the player closed during the screen
    again.start(FP)
    assert again.done == {'a'}


def test_a_cleared_cache_prepares_again_from_scratch(tmp_path):
    record = Record(tmp_path)
    record.start(FP)
    record.item('a')
    record.finish(gpu_prepare.DONE, objects=200)
    record.item('b', 'sharpen:x.glsl:sdr', 'shader')
    again = Record(tmp_path)
    assert again.reason(FP, cache_objects=0) == 'cache'
    again.start(FP, fresh=True)
    assert again.done == set()
    assert again.failed == {'sharpen:x.glsl:sdr': 'shader'}     # still the same GPU, driver and mpv build
    assert again.data['state'] == gpu_prepare.DONE


def test_a_cleared_shader_cache_is_detected_before_an_interrupted_screen(tmp_path):
    record = Record(tmp_path)
    record.start(FP)
    record.item('old program')
    record.finish(None, objects=1)
    assert Record(tmp_path).reason(FP, cache_objects=0) == 'cache'


def test_a_new_fingerprint_drops_what_the_old_one_prepared_and_failed(tmp_path):
    record = Record(tmp_path)
    record.start(FP)
    record.item('a', 'sharpen:x.glsl:sdr', 'shader')
    assert Record(tmp_path).failed == {'sharpen:x.glsl:sdr': 'shader'}
    record.start({**FP, 'driver': 'new'})
    assert record.done == set() and record.failed == {}


def test_an_unreadable_record_is_a_first_launch(tmp_path):
    (tmp_path / gpu_prepare.RECORD_NAME).write_text('{not json', encoding='utf-8')
    assert Record(tmp_path).reason(FP) == gpu_prepare.FIRST
    for old in (0, 1, 2):   # 1: without the hook formats on Direct3D 11; 2: peak detection at the brightest pixel
        (tmp_path / gpu_prepare.RECORD_NAME).write_text(json.dumps({'version': old, 'fingerprint': FP}),
                                                        encoding='utf-8')
        assert Record(tmp_path).reason(FP) == gpu_prepare.FIRST, old


def test_the_record_lives_in_the_shader_cache_folder():
    assert gpu_prepare.RECORD_NAME == 'luxacris-prepared.json'


def test_one_preparation_per_shader_cache(tmp_path):
    """Two player windows (--new-window) at the first launch: only the first prepares and writes
    the record; the second may once the first has let go."""
    first, second = gpu_prepare.Lock(tmp_path), gpu_prepare.Lock(tmp_path)
    try:
        assert first.acquire() and first.acquire()          # held: asking again is fine
        assert not second.acquire()
        first.release()
        assert second.acquire()
    finally:
        first.release()
        second.release()


def test_cache_objects_counts_the_compiled_objects(tmp_path):
    for name in ('shader_0123', 'shader_4567', 'luxacris-rca-warm.json', gpu_prepare.RECORD_NAME):
        (tmp_path / name).write_text('x')
    assert gpu_prepare.cache_objects(tmp_path) == 2
    assert gpu_prepare.cache_objects(tmp_path / 'missing') == 0


# ---------------------------------------------------------------- what is prepared
VULKAN = Context('vulkan', (3840, 2160), hdr_display=False, mma=True, double_models=('clean', 'max'),
                 restore=True, double='clean', deband=('quality', 'compressed'))
D3D11 = Context('d3d11', (1920, 1080), restore=True)


def test_every_option_kind_and_size_is_planned_once():
    for context in (VULKAN, D3D11):
        items = plan(context)
        assert len({item.key for item in items}) == len(items)
        assert len({item.job for item in items}) == len(items)
        assert {item.group for item in items} == {'picture', 'restore', 'double', 'deband', 'denoise', 'chroma',
                                                  'sharpen', 'dither', 'downscale', 'upscale', 'motion'}
        assert {item.kind for item in items} == set(gpu_prepare.SOURCES)
        assert all(item.weight == gpu_prepare.WEIGHTS[context.api][item.group] for item in items)
        assert {item.job[0].api for item in items if item.group == 'chroma'} == {context.api}


def test_a_size_the_doubler_does_not_make_is_left_out_of_the_plan(monkeypatch):
    from luxacris import doubler
    monkeypatch.setattr(doubler, 'compile_class', lambda *args, **kwargs: None)
    for context in (VULKAN, VULKAN._replace(mma=False, double_models=('clean',))):
        items = plan(context)
        assert items and not any(item.group == 'double' for item in items)


def test_the_screen_prepares_what_is_switched_on_for_the_common_kinds_first():
    items = plan(VULKAN)
    screen = [item for item in items if item.screen]
    assert items[:len(screen)] == screen                      # on screen first
    assert {item.kind for item in screen} <= set(gpu_prepare.SCREEN_KINDS)      # HLG after the screen
    groups = {item.group for item in screen}
    assert {'picture', 'restore', 'double', 'deband', 'chroma'} <= groups
    assert not {'denoise', 'sharpen', 'motion', 'dither'} & groups     # switched off
    assert {i.key for i in screen if i.group == 'double'} == {
        'double-clean-sdr8-1080p-mma', 'double-clean-sdr10-1080p-mma', 'double-clean-hdr10-1080p-mma'}
    # Chroma · detail, the default: the usual siting of SDR and HDR10, alone and with Double
    assert {i.key for i in screen if i.group == 'chroma'} == {
        'chroma-left-sdr8', 'chroma-left-double-sdr8', 'chroma-top-left-hdr10', 'chroma-top-left-double-hdr10'}
    assert {i.key for i in plan(D3D11) if i.screen and i.group == 'chroma'} == {'chroma-left-sdr8',
                                                                                 'chroma-top-left-hdr10'}
    assert not [i for i in plan(VULKAN._replace(chroma=False)) if i.screen and i.group == 'chroma']
    # nothing switched on: only libplacebo's own passes and Rescale's plugins on screen
    off = Context('d3d11', (1920, 1080), restore=False, rescale=False, chroma=False)
    assert {item.group for item in plan(off) if item.screen} == {'picture'}


def test_double_without_matrix_cores_prepares_the_layout_of_its_api():
    """Vulkan without matrix cores runs the plain variant in Vulkan's gate layout (doubler.layout): its
    own warm-up class and key; Direct3D 11 keeps the default."""
    from luxacris import doubler
    plain = {item.key: item for item in plan(VULKAN._replace(mma=False)) if item.group == 'double'}
    assert 'double-clean-sdr8-1080p-vk' in plain and not any(key.endswith('-mma') for key in plain if '-clean-' in key)
    assert plain['double-clean-sdr8-1080p-vk'].job[0] == doubler.WarmClass('clean', 1920, 1088, 8, api='vulkan')
    d3d11 = {item.key: item for item in plan(VULKAN._replace(api='d3d11', mma=False)) if item.group == 'double'}
    assert d3d11['double-clean-sdr8-1080p'].job[0] == doubler.WarmClass('clean', 1920, 1088, 8)


def test_upscale_prepares_the_shader_for_the_renderer(tmp_path):
    from luxacris import plugin_shaders, upscale, user_shaders
    for api in ('vulkan', 'd3d11'):
        items = [item for item in plan(VULKAN._replace(api=api, mma=False)) if item.group == 'upscale']
        shader = plugin_shaders.shader_file('upscale', plugin_shaders.Source(8, 8), tmp_path, api=api)
        assert shader.read_text(encoding='utf-8') == upscale.generate(api=api)
        assert items and all(item.job[0].shader(tmp_path) == shader for item in items)
        passes = user_shaders.parse(shader.read_text(encoding='utf-8')).passes

        def programs(src, dst):
            return tuple(i for i, p in enumerate(passes)
                         if user_shaders.evaluate_rpn(p.when, {'HOOKED': src, 'OUTPUT': dst}))

        wanted = {programs(src, (3840, 2160)) for src in [(2560, 1440), (1920, 1080), (1280, 720)]}
        for kind in ('sdr8', 'hdr10', 'hlg'):
            jobs = [item.job[0] for item in items if item.kind == kind]
            assert len(jobs) == len(wanted)
            assert {programs((j.width, j.height), j.window) for j in jobs} == wanted
            if api == 'vulkan':
                assert all(j.window != shader_warmup.SMALL for j in jobs)


def test_double_goes_on_screen_only_where_it_doubles_1080p():
    items = plan(VULKAN._replace(display=(1920, 1080)))
    assert not any(item.screen for item in items if item.group == 'double')


def test_the_plan_covers_the_gaps_of_the_background_warm_up():
    """HDR10 and HLG sources, 4K 10-bit Deband, Double and Denoise beyond 1080p, the later stages
    and libplacebo's own passes (design 11.22)."""
    keys = {item.key for item in plan(VULKAN)}
    assert {'picture-hdr10-4K', 'picture-hlg-1080p', 'restore-hdr10-4K-mma', 'deband-quality-sdr10',
            'deband-compressed-hdr10', 'denoise-strong-temporal-sdr8-4K', 'double-max-hlg-1440p-mma',
            'double-clean-sdr8-720p-mma', 'chroma-centre-double-hdr10', 'sharpen-high-sdr-hlg',
            'dither-10-hdr10', 'upscale-hlg', 'downscale-pq-12px-hdr10',
            'motion-3840x2160-sdr-sdr8'} <= keys


@pytest.mark.parametrize('api,limit,small', [('vulkan', 16384, True), ('vulkan', 32768, False),
                                              ('d3d11', 16384, False)])
@pytest.mark.parametrize('selected', ['medium', 'strong-temporal'])
def test_denoise_prepares_the_players_programs(api, limit, small, selected, monkeypatch, tmp_path):
    from luxacris import denoise, matrix_cores, shader_warmup
    gpu = matrix_cores.Device('GPU', 1, shared_memory=limit, workgroup_invocations=512, workgroup_size=(16, 32, 1))
    monkeypatch.setattr(matrix_cores, 'answered', lambda: gpu)
    jobs = [i.job[0] for i in plan(VULKAN._replace(api=api, denoise=selected)) if i.group == 'denoise']

    def large(cls):
        return api == 'd3d11' or (not small and not cls.strength.endswith('-temporal'))

    def vulkan(cls):
        return api == 'vulkan' and not small and cls.width == 3840 and not cls.after

    assert jobs and all((c.small, c.large, c.vulkan) == (small, large(c), vulkan(c)) for c in jobs)
    from types import SimpleNamespace
    worker = SimpleNamespace(shaders=tmp_path, before_grain=False)
    for cls in (next(c for c in jobs if c.width == 3840 and not c.after and c.strength == 'medium'),
                next(c for c in jobs if c.width == 3840 and c.strength.endswith('-temporal')), next(c for c in jobs if c.after)):
        expected = denoise.shader_path(cls.format, cls.strength, tmp_path, small=small, large=large(cls), vulkan=vulkan(cls))
        assert not expected.exists()
        assert shader_warmup.RcaWarmup._path(worker, cls) == expected
        assert shader_warmup.RcaWarmup._shader(worker, cls) == expected
        assert expected.read_text(encoding='utf-8') == denoise.generate(
            cls.width, cls.height, cls.bits, cls.sub, cls.strength, after=cls.after, small=small, large=large(cls),
            vulkan=vulkan(cls))


def test_denoise_after_the_dolby_vision_layer_is_prepared_in_the_background():
    """The form after a full enhancement layer (UHD Blu-ray: 4K 10-bit, top-left), each level (Temporal does not
    run after the layer), on the HDR10 clip after the screen (it serves a FEL title's programs but for 1-2
    objects)."""
    from luxacris import denoise as dnz
    items = {item.key: item for item in plan(VULKAN._replace(denoise='medium'))}
    assert not [key for key in items if key.startswith('denoise-el-') and key.endswith('-temporal-hdr10-4K')]
    for strength in ('medium', 'strong'):
        item = items[f'denoise-el-{strength}-hdr10-4K']
        cls, source = item.job
        assert (cls.format.after, cls.width, cls.height, cls.bits, cls.strength) == ('top-left', 3840, 2160, 10,
                                                                                      strength)
        assert source == gpu_prepare.SOURCES['hdr10'] and not item.screen and item.step == 'Denoise · 4K Dolby Vision'
    assert items['denoise-medium-hdr10-4K'].job[0].after == ''           # the planes' form apart


def test_denoise_is_prepared_at_the_cropped_sizes_in_use():
    """Films encoded without their black bars (CROPPED_SIZES, the common cropped film sizes): Denoise's
    strength in use, at each size in the kind those films come in, in the background. Deband has no item
    of a size: its one item per kind and preset serves them."""
    items = {item.key: item for item in plan(VULKAN._replace(denoise='medium'))}
    cropped = {key for key, item in items.items() if item.group in ('deband', 'denoise') and 'x' in key.split('-')[-1]}
    expected = set()
    for (w, h), kinds in gpu_prepare.CROPPED_SIZES.values():
        for kind in kinds:
            expected.add(f'denoise-medium-{kind}-{w}x{h}')
    assert cropped == expected and len(expected) == 3
    denoise = items['denoise-medium-sdr10-3840x1600']
    assert (denoise.job[0].width, denoise.job[0].height, denoise.job[0].bits) == (3840, 1600, 10)
    assert denoise.job[1] == gpu_prepare.SOURCES['sdr10'] and denoise.step == 'Denoise · 4K 2.40:1 10-bit SDR'
    assert not any(items[key].screen for key in cropped)
    # Only what is in use: Denoise off
    assert not [i for i in plan(VULKAN) if i.group in ('deband', 'denoise') and 'x' in i.key.split('-')[-1]]
    assert not [i for i in plan(D3D11) if i.group in ('deband', 'denoise') and 'x' in i.key.split('-')[-1]]


def test_deband_is_prepared_once_per_kind_and_preset_for_every_size():
    """Deband's programs serve every size up to 4096x2304 (its compile class), so one item per kind and
    preset prepares 1080p, 4K and the cropped film sizes alike: the item's job is the job the player asks
    for with a video of any of them. On screen: the presets in use, for the kinds of most films."""
    from luxacris import pmp_deband
    from luxacris import shader_warmup as sw
    context = VULKAN._replace(deband=('compressed',))
    deband = {item.key: item for item in plan(context) if item.group == 'deband'}
    assert set(deband) == {f'deband-{preset}-{kind}' for preset in pmp_deband.PRESETS for kind in gpu_prepare.SOURCES}
    sizes = [*gpu_prepare.SIZES.values(), *(size for size, _ in gpu_prepare.CROPPED_SIZES.values()), (1280, 720)]
    for kind in gpu_prepare.SOURCES:
        for preset in pmp_deband.PRESETS:
            item = deband[f'deband-{preset}-{kind}']
            for size in sizes:
                video = pmp_deband.VideoFormat(*size, gpu_prepare.BITS[kind], (2, 2))
                assert item.job[0] == sw.deband_class(video, preset), (kind, preset, size)
            assert item.job[1] == gpu_prepare.SOURCES[kind] and item.step == f'Deband · {gpu_prepare.KIND_NAMES[kind]}'
            assert item.screen == (preset == 'compressed' and kind in gpu_prepare.SCREEN_KINDS)


def test_motion_is_prepared_at_the_full_screen_and_downscale_at_three_sizes():
    items = {item.key: item for item in plan(D3D11)}
    motion = items['motion-1920x1080-sdr-sdr8'].job[0]
    assert motion.variant == (1920, 1080, 'sdr') and motion.window == (1920, 1080)
    fewer = items['motion-1920x1080-sdr-fewer-sdr8']        # Partial and Smooth below the display's rate
    assert fewer.job[0].variant == (1920, 1080, 'sdr', True) and fewer.screen == items['motion-1920x1080-sdr-sdr8'].screen
    windows = [items[f'downscale-bt.1886-{n}px-sdr8'].job[0].window for n in (40, 20, 12)]
    assert windows == list(gpu_prepare.DOWNSCALE_WINDOWS)
    picture = items['picture-sdr8-4K'].job[0]
    assert (picture.plugin, picture.width, picture.height, picture.window) == ('', 3840, 2160, (1920, 1080))


def test_the_design_pages_counts_are_the_plans():
    """Design 11.22's counts on a 4K SDR desktop with the defaults and the player's mpv build (Double Movie
    chosen, both Deband presets, Chroma · detail, Rescale on, Sharpen at CONVERTED) are the plan's own: a change
    to the plan changes them."""
    import re
    from pathlib import Path
    from luxacris import config, doubler, pmp_deband
    text = (Path(__file__).resolve().parents[1] / 'docs' / 'local-player-design.md').read_text(encoding='utf-8')
    found = re.search(r'Vulkan with matrix cores (\d+) items, Direct3D 11 (\d+) \(.*?\), (\d+) and (\d+) of them on screen '
                      r'.*?With Denoise on .*?the plans have (\d+) and (\d+) items, (\d+) and (\d+) on screen', text)
    assert found, 'design 11.22 no longer counts the plan'
    # the defaults' choices as local_app._prepare_context reads them (the switches: Deband, Sharpen, Restore's
    # artifact pass, Chroma and Rescale on, Denoise off, Auto gives Motion Off for the calibration clips here)
    deband = config.DEBANDERS[config.DEFAULT_DEBANDER]
    sharpen = config.SHARPENERS[config.DEFAULT_SHARPENER]
    counted = []
    for denoise in ('', config.denoise_mode(config.DEFAULT_DENOISER, config.DEFAULT_DENOISE_TEMPORAL)):
        for api, mma in (('vulkan', True), ('d3d11', False)):
            models = tuple(m for m in ('clean', 'streamed', 'max')
                           if doubler.shipped(m) and (m not in doubler.MATRIX_ONLY or mma))
            items = plan(Context(
                api, (3840, 2160), False, mma, models, restore=True,
                double=config.DOUBLER_MODELS[config.DEFAULT_RESCALE_DOUBLE],
                deband=tuple(pmp_deband.PRESETS) if deband == 'auto' else (deband,), denoise=denoise, chroma=True,
                sharpen='' if sharpen == 'auto' else sharpen,
                motion=False, rescale=True, converted=True))
            counted.append((len(items), sum(1 for item in items if item.screen)))
    (vk, vk_on), (dx, dx_on), (vk_dn, vk_dn_on), (dx_dn, dx_dn_on) = counted
    assert tuple(map(int, found.groups())) == (vk, dx, vk_on, dx_on, vk_dn, dx_dn, vk_dn_on, dx_dn_on)


def test_motions_forms_for_frames_faster_than_the_refreshes_are_prepared_after_the_screen():
    """Motion's four forms for frames faster than the refreshes (a faster video or speed), at the picture a 16:9
    video takes on the full screen, per source kind and output transfer: in the background, Motion on or off (a 24p
    film at its own speed never runs them); OVER2 and OVER3 only where they run at the picture's size
    (motion.SOURCE_MAX)."""
    from luxacris import motion
    names = {'full': motion.FULL, 'lighter': motion.LIGHTER, 'over2': motion.OVER2, 'over3': motion.OVER3}
    for context in (D3D11, D3D11._replace(motion=True), VULKAN._replace(hdr_display=True)):
        items = {item.key: item for item in plan(context)}
        w, h = context.display
        for trc in gpu_prepare.outputs(context):
            for kind in ('sdr8', 'hdr10', 'hlg'):
                for name, form in names.items():
                    item = items[f'motion-{w}x{h}-{trc}-{name}-{kind}']
                    job = item.job[0]
                    assert (job.plugin, job.variant, job.window) == ('motion', (w, h, trc, False, form), (w, h))
                    assert not item.screen and item.group == 'motion' and item.kind == kind
                    assert item.step == f'Motion · {gpu_prepare.KIND_NAMES[kind]}, frames faster than the refreshes'
    large = {item.key for item in plan(D3D11._replace(display=(5120, 2880)))}
    assert {'motion-5120x2880-sdr-full-sdr8', 'motion-5120x2880-sdr-lighter-sdr8'} <= large
    assert not {key for key in large if '-over' in key}


def test_motion_is_prepared_at_the_picture_a_16_9_video_takes_on_the_screen():
    """On a screen that is not 16:9 mpv shows a 1080p video in bands, and Motion's shader is written at the
    picture's size (a shader at the screen's size never runs: its job would wait out its time each launch): every
    Motion item is at that picture (mpv's own rounding: 1365x768 on 1366x768), its job in a window of the screen,
    the forms over 2 and 3 frames a refresh judged at the picture."""
    from luxacris import motion
    for screen, pic in (((3840, 2160), (3840, 2160)), ((1920, 1200), (1920, 1080)), ((2560, 1080), (1920, 1080)),
                        ((3440, 1440), (2560, 1440)), ((1366, 768), (1365, 768)), ((1280, 800), (1280, 720)),
                        ((3840, 2400), (3840, 2160))):
        assert gpu_prepare.picture(*screen) == pic
        items = [item for item in plan(D3D11._replace(display=screen, motion=True)) if item.group == 'motion']
        assert len(items) == 3 * (2 + 4)            # the transfers' rate, fewer and four forms, per source kind
        for item in items:
            job = item.job[0]
            assert item.key.startswith(f'motion-{pic[0]}x{pic[1]}-') and job.variant[:2] == pic
            assert job.window == screen and (job.width, job.height) == (1920, 1080)
    assert gpu_prepare.picture(5120, 3200) == (5120, 2880)
    # mpv's own arithmetic, read from the picture it showed on both APIs where it differs from the plain one:
    # single precision (1007, not 1008), the fit by height when the width just fits (<=), whole pixels cut, not
    # rounded (565.875 is 565); by height on a screen wider than 16:9
    for screen, pic in (((1008, 567), (1007, 567)), ((1365, 768), (1365, 768)), ((1006, 600), (1006, 565)),
                        ((640, 240), (426, 240)), ((683, 384), (682, 384)), ((500, 300), (500, 281))):
        assert gpu_prepare.picture(*screen) == pic, screen
    assert not any('-over' in item.key for item in plan(D3D11._replace(display=(5120, 3200))))


def test_an_hdr_desktop_prepares_both_forms_of_hdr10s_output_pass():
    """On the player's build a PQ video's output pass maps a scene above a PQ display's peak and passes one
    below it untouched (libplacebo-0002): on an HDR desktop HDR10's libplacebo passes are prepared from the grey
    clip and again from one at 10 000 nits mastered for 10 000, at each size and window, on screen where the grey
    ones are. An SDR desktop maps every HDR10 scene: its plan is unchanged (tests/test_hdr_prepare_mpv.py)."""
    for context in (VULKAN, D3D11):
        sdr = plan(context)
        assert not any(item.key.endswith('-above-peak') for item in sdr)
        hdr = {item.key: item for item in plan(context._replace(hdr_display=True))}
        assert len(hdr) == len(sdr) + 3 + sum(1 for item in sdr if item.group in ('sharpen', 'motion'))
        # the later stages' PQ output too
        for size in ('1080p', '4K', '4K-window'):
            grey, above = hdr[f'picture-hdr10-{size}'], hdr[f'picture-hdr10-{size}-above-peak']
            assert above.job[0] == replace(grey.job[0], variant=shader_warmup.ABOVE_PEAK)
            assert grey.job[1] == gpu_prepare.SOURCES['hdr10'] and above.job[1] == gpu_prepare.ABOVE_PEAK_SOURCE
            assert dict(above.job[1])['max-luma'] == 10000 and dict(above.job[1])['max-cll'] == 10000
            assert [k for k, _ in above.job[1]] == [k for k, _ in grey.job[1]]
            assert (above.screen, above.kind, above.group) == (grey.screen, 'hdr10', 'picture')
            assert above.step == grey.step + ', bright scenes'
            # the record keeps them apart (it leaves the mastering metadata out of its key)
            assert above.job[0].stem(None) == grey.job[0].stem(None).replace('picture@', 'picture-above-peak@')
        assert [hdr[f'picture-hdr10-{s}-above-peak'].screen for s in ('1080p', '4K', '4K-window')] == [True, True, False]


def test_an_hdr_desktop_prepares_the_later_stages_for_pq_too():
    sdr = {item.key for item in plan(D3D11) if item.group == 'sharpen'}
    hdr = {item.key for item in plan(D3D11._replace(hdr_display=True)) if item.group == 'sharpen'}
    assert all('-sdr-' in key for key in sdr) and sdr < hdr
    assert 'sharpen-medium-pq-hdr-hdr10' in hdr        # a PQ source on a PQ output: its own amount


def test_sharpen_is_prepared_at_converted_where_the_build_has_it():
    chosen = D3D11._replace(sharpen='medium')
    output = {item.key: item for item in plan(chosen) if item.group == 'sharpen'}
    both = {item.key: item for item in plan(chosen._replace(converted=True)) if item.group == 'sharpen'}
    assert not any('converted' in key for key in output)
    assert set(output) < set(both) and {key.replace('-converted', '') for key in both} == set(output)
    # on screen: the form the player hooks, CONVERTED, Motion at film rates too
    assert {k for k, i in output.items() if i.screen} == {'sharpen-medium-sdr-sdr8', 'sharpen-medium-sdr-hdr10'}
    assert {k for k, i in both.items() if i.screen} == {'sharpen-medium-sdr-converted-sdr8',
                                                         'sharpen-medium-sdr-converted-hdr10'}
    moving = {i.key for i in plan(chosen._replace(converted=True, motion=True)) if i.group == 'sharpen' and i.screen}
    assert moving == {k for k, i in both.items() if i.screen}
    job = both['sharpen-medium-sdr-converted-sdr8'].job[0]
    assert job.variant == ('medium', 'sdr', False, 'CONVERTED')


def test_sources_follow_what_mpv_reports():
    """Each kind's source is what shader_warmup.source makes of mpv's video-params for such a video."""
    params = {'pixelformat': 'p010', 'colormatrix': 'bt.2020-ncl', 'colorlevels': 'limited', 'primaries': 'bt.2020',
              'gamma': 'pq', 'light': 'display', 'chroma-location': 'uhd', 'min-luma': 0.005, 'max-luma': 1000.0,
              'max-cll': 1000, 'max-fall': 400}
    assert shader_warmup.source(params) == gpu_prepare.SOURCES['hdr10']
    sdr = {'pixelformat': 'nv12', **dict(gpu_prepare._SDR)}
    assert shader_warmup.source(sdr) == gpu_prepare.SOURCES['sdr8']


def test_signatures_name_the_plugin_its_class_its_shader_build_and_the_transfer():
    items = {item.key: item for item in plan(VULKAN)}
    restore = items['restore-sdr8-1080p-mma']
    signature = gpu_prepare.signature('restore', *restore.job, 'rca-1080p-abc123')
    assert signature.startswith('restore:VideoFormat(') and signature.endswith(':sdr@rca-1080p-abc123')
    # another build of the shader (new weights or generator) is another signature
    assert gpu_prepare.signature('restore', *restore.job, 'rca-1080p-def456') != signature
    deband = items['deband-quality-hdr10']       # its compile class's size: every size it serves
    assert gpu_prepare.signature('deband', *deband.job, 'd1') == 'deband:1920x1080:10:(2, 2):quality:pq@d1'
    assert gpu_prepare.signature('sharpen', None, {'gamma': 'hlg'}, 'x.glsl') == 'sharpen:x.glsl:hlg'
    denoise = items['denoise-medium-sdr8-1080p']
    cls, src = denoise.job
    assert gpu_prepare.signature('denoise', cls, src, 'old-name') == (
        "denoise:DenoiseClass(width=1920, height=1080, bits=8, sub=(2, 2), strength='medium', after=''):sdr@old-name")
    assert gpu_prepare.signature('picture', None, (), None) is None
    assert gpu_prepare.signature('restore', *restore.job, '') is None


def test_item_keys_carry_their_shaders_build(tmp_path):
    """named: each key ends in the warm-up job's name (a digest of its shader's generator and
    weights), so an app update re-prepares exactly the shaders it changed."""
    qapp()
    warmup = shader_warmup.RcaWarmup(None, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders')
    items = plan(D3D11)
    named = gpu_prepare.named(items, warmup.name)
    assert [i.key.split('@')[0] for i in named] == [i.key for i in items]
    for item in named:
        assert item.name and item.key == f'{item.key.split("@")[0]}@{item.name}'
        assert item.name == warmup.stem(item.job[0])         # what the warm-up records it by
    assert gpu_prepare.named(items[:1], lambda cls: (_ for _ in ()).throw(OSError()))[0] == items[0]


# ---------------------------------------------------------------- progress
def item(key, weight=1.0, screen=True, group='restore', kind='sdr8'):
    return Item(key, f'Restore · {key}', (key, ()), group, screen, weight, kind)


def test_progress_follows_the_measured_weights_and_names_the_step():
    a, b, c = item('a', 1.0), item('b', 3.0), item('c', 6.0)
    progress = Progress([a, b, c])
    assert progress.step() == '' and progress.fraction == 0.0
    progress.started(a)
    progress.started(b)
    assert progress.step() == 'Restore · a (1 of 3)'
    progress.ended(a)
    assert progress.step() == 'Restore · b (2 of 3)' and progress.fraction == pytest.approx(0.1)
    progress.ended(b, False, 'shader')
    assert progress.fraction == pytest.approx(0.4) and progress.failures == [(b, 'shader')]


def test_direct3d_11_runs_a_lane_per_four_cpus():
    """FXC compiles on the CPU, one thread per warm-up mpv: Direct3D 11's lanes follow the CPUs."""
    assert prepare_screen.lanes('d3d11', cpus=24) == 6 and prepare_screen.lanes('d3d11', cpus=64) == 6
    assert prepare_screen.lanes('d3d11', cpus=12) == 3 and prepare_screen.lanes('d3d11', cpus=4) == 2
    assert prepare_screen.lanes('vulkan', cpus=4) == prepare_screen.LANES['vulkan'] == 3
    assert prepare_screen.lanes('opengl') == 1


def test_the_time_left_is_said_in_plain_words():
    assert prepare_screen.remaining_text(None) == ''
    assert prepare_screen.remaining_text(20) == 'Less than a minute left'
    assert prepare_screen.remaining_text(61) == 'About 1 minute left'
    assert prepare_screen.remaining_text(250) == 'About 4 minutes left'


# ---------------------------------------------------------------- the screen's state machine
class FakeLane(QObject):
    released = Signal()
    admit = None
    done = Signal(object, bool, str)
    made = []

    def __init__(self, warm=()):
        super().__init__()
        self.requests, self.stopped, self.withdrawn, self.retired = [], False, 0, False
        self.warm = set(warm)
        self.tried = set()
        self.names = {}
        self.retiring = {}
        self.target = None
        self.arguments = None
        self.current = None
        FakeLane.made.append(self)

    @property
    def busy(self):
        return self.current is not None

    def is_warm(self, job):
        return job in self.warm

    def ready(self, job):
        return job in self.warm or job in self.tried

    def named(self, cls, stem):
        self.names[cls] = stem

    def forget(self, job):
        self.tried.discard(job)

    def stem(self, cls):
        return self.names.get(cls) or 'stem'

    def request(self, prewarm=()):
        if self.admit is not None and not self.admit(self):
            return
        self.requests.append(prewarm)
        self.current = prewarm[0]

    def finish(self, ok=True, why=''):
        job, self.current = self.current, None
        self.released.emit()
        self.tried.add(job)
        self.done.emit(job, ok, why)

    def retire(self):
        self.retired = True
        self.current = None
        self.released.emit()

    def withdraw(self):
        self.withdrawn += 1
        self.current = None

    def stop(self):
        self.stopped = True
        self.current = None


class FakePlayer(QObject):
    def __init__(self, tmp_path):
        super().__init__()
        self.rca_warmup = types.SimpleNamespace(target=None, cache=tmp_path, warm=set())
        self.may_run = True
        self.calibrations, self.ended, self.failures = [], [], []
        self.callback = None
        self.measured = False

    def preparation_arguments(self, kind):
        return [f'--kind={kind}']

    def preparation_may_run(self):
        return self.may_run

    def can_calibrate(self):
        return True

    def calibrate(self, calibration, done):
        self.calibrations.append(calibration)
        self.callback = done

    def calibration_measured(self):
        return self.measured

    def end_calibration(self, ok):
        self.ended.append(ok)
        callback, self.callback = self.callback, None
        if callback:
            callback(ok)

    def prepared_failure(self, signature, step):
        self.failures.append((signature, step))


def settle():
    app = qapp()
    for _ in range(5):
        app.processEvents()


def running(preparation):
    return {lane: item.key for lane, item in preparation.running.items()}


@pytest.fixture
def lanes():
    FakeLane.made = []
    return FakeLane.made


def preparation(tmp_path, items, calibrations=(), lanes=2, warm=()):
    qapp()
    player = FakePlayer(tmp_path)
    record = Record(tmp_path)
    record.start(FP)
    prep = prepare_screen.Preparation(player, items, calibrations, record, lanes=lanes,
                                      make_lane=lambda: FakeLane(warm))
    return player, record, prep


def test_the_screen_compiles_in_lanes_then_measures_then_continues_in_the_background(tmp_path, lanes):
    items = [item('a'), item('b'), item('c'), item('later', screen=False)]
    calibration = prepare_screen.Calibration(tmp_path / 'clip.mkv', '1080p SDR')
    player, record, prep = preparation(tmp_path, items, [calibration])
    ended = []
    prep.screen_ended.connect(ended.append)
    prep.start()
    assert prep.state == 'compiling' and prep.active and len(lanes) == 2
    assert sorted(running(prep).values()) == ['a', 'b']
    assert lanes[0].arguments() == ['--kind=sdr8']          # the item's kind of video
    assert prep.step().startswith('Compiling Restore · a (1 of 3)')
    lanes[0].finish()
    settle()
    assert sorted(running(prep).values()) == ['b', 'c'] and prep.fraction() == pytest.approx(0.3)
    lanes[1].finish()
    lanes[0].finish()
    settle()
    assert prep.state == 'measuring' and player.calibrations == [calibration]
    assert all(lane.retired for lane in lanes) and prep.lanes == []     # no warm-up shares the GPU with it
    assert prep.step() == 'Measuring this GPU · 1080p SDR' and prep.fraction() == pytest.approx(0.9)
    player.callback(True)
    settle()
    assert ended == [gpu_prepare.DONE] and prep.state == 'background' and not prep.active
    assert Record(tmp_path).data['state'] == gpu_prepare.DONE
    assert running(prep) == {lanes[-1]: 'later'} and len(prep.lanes) == prepare_screen.BACKGROUND_LANES
    finished = []
    prep.finished.connect(lambda: finished.append(True))
    lanes[-1].finish()
    settle()
    assert finished == [True] and prep.state == 'done'
    assert Record(tmp_path).done == {'a', 'b', 'c', 'later'}


def test_skipping_stops_all_lanes_but_one_and_puts_their_jobs_first_in_line(tmp_path, lanes):
    items = [item('a'), item('b'), item('c'), item('later', screen=False)]
    player, record, prep = preparation(tmp_path, items, lanes=3)
    ended = []
    prep.screen_ended.connect(ended.append)
    prep.start()
    lanes[2].finish()
    settle()
    prep.skip()
    settle()
    assert ended == [gpu_prepare.BACKGROUND] and prep.state == 'background'
    assert Record(tmp_path).data['state'] == gpu_prepare.BACKGROUND
    # without waiting for their mpvs (RcaWarmup.retire): nothing stops on the GUI thread
    assert len(prep.lanes) == 1 and lanes[1].retired and lanes[2].retired and not lanes[0].retired
    assert not any(lane.stopped for lane in lanes)
    # the first lane goes on; what the stopped one ran is first in line again
    assert running(prep) == {lanes[0]: 'a'} and [i.key for i in prep.pending] == ['b', 'later']
    lanes[0].finish()
    settle()
    assert running(prep) == {lanes[0]: 'b'}
    prep.skip()                     # not on screen any more: nothing happens
    assert ended == [gpu_prepare.BACKGROUND]


def test_skipping_while_measuring_stops_the_clip_and_measures_nothing_more(tmp_path, lanes):
    calibrations = [prepare_screen.Calibration(tmp_path / f'{n}.mkv', n) for n in ('one', 'two')]
    player, record, prep = preparation(tmp_path, [item('a')], calibrations)
    prep.start()
    lanes[0].finish()
    settle()
    assert prep.state == 'measuring' and len(player.calibrations) == 1
    prep.skip()
    settle()
    assert player.ended == [False] and len(player.calibrations) == 1 and prep.state in ('background', 'done')


def test_a_calibration_that_takes_too_long_is_given_up(tmp_path, lanes, monkeypatch):
    monkeypatch.setattr(prepare_screen, 'CALIBRATION_S', 0.01)
    player, record, prep = preparation(tmp_path, [], [prepare_screen.Calibration(tmp_path / 'x.mkv', 'x')])
    prep.start()
    assert prep.state == 'measuring'
    deadline = time.monotonic() + 2
    while prep.state == 'measuring' and time.monotonic() < deadline:
        settle()
    assert player.ended == [False] and prep.measured[0][1] is False


def test_a_calibration_whose_whole_chain_was_measured_ends_measured_at_the_timeout(tmp_path, lanes, monkeypatch):
    monkeypatch.setattr(prepare_screen, 'CALIBRATION_S', 0.01)
    player, record, prep = preparation(tmp_path, [], [prepare_screen.Calibration(tmp_path / 'x.mkv', 'x')])
    player.measured = True          # only a stepped chain's entry was still missing
    prep.start()
    deadline = time.monotonic() + 2
    while prep.state == 'measuring' and time.monotonic() < deadline:
        settle()
    assert player.ended == [True] and prep.measured[0][1] is True


def test_warm_items_count_at_once(tmp_path, lanes):
    items = [item('a'), item('b')]
    player, record, prep = preparation(tmp_path, items, warm={items[0].job})
    prep.start()
    assert running(prep) == {lanes[0]: 'b'} and prep.progress.done == 1


def test_a_shader_that_does_not_compile_is_recorded_and_turned_off(tmp_path, lanes):
    sharpen = Item('sharpen-x', 'Sharpen · SDR', (shader_warmup.PluginClass('sharpen', ('medium', 'sdr', False)),
                                                  gpu_prepare.SOURCES['sdr8']), 'sharpen', True, 1.0, 'sdr8')
    player, record, prep = preparation(tmp_path, [sharpen])
    prep.start()
    lanes[0].finish(False, shader_warmup.SHADER)
    settle()
    [(signature, step)] = player.failures
    assert signature.startswith('sharpen:sharpen-medium-sdr-') and signature.endswith('.glsl:sdr')
    assert step == 'Sharpen · SDR'
    assert Record(tmp_path).failed == {signature: shader_warmup.SHADER}
    assert prep.progress.failures == [(sharpen, shader_warmup.SHADER)]


@pytest.mark.parametrize('why', [shader_warmup.TIMED_OUT, shader_warmup.NO_MPV, shader_warmup.NO_FILE,
                                 shader_warmup.NO_PASSES])
def test_a_warm_up_that_could_not_run_is_tried_again_and_not_recorded(tmp_path, lanes, why):
    """Only a compile or a shader that does not compile is recorded; a warm-up that could not run
    is tried once more after the rest, and at the next launch."""
    player, record, prep = preparation(tmp_path, [item('a'), item('b')], lanes=1)
    prep.start()
    lanes[0].finish(False, why)
    settle()
    assert player.failures == [] and Record(tmp_path).failed == {} and Record(tmp_path).done == set()
    assert running(prep) == {lanes[0]: 'b'}
    lanes[0].finish()
    settle()
    # the screen has ended; 'a' goes again in the background, once
    assert prep.state == 'background' and running(prep) == {lanes[-1]: 'a'}
    lanes[-1].finish(False, why)
    settle()
    assert prep.state == 'done' and Record(tmp_path).done == {'b'}
    assert Record(tmp_path).data['state'] == gpu_prepare.DONE and 'a' not in Record(tmp_path).done


def test_a_job_a_lane_tried_already_ends_unrecorded(tmp_path, lanes):
    """ready() without is_warm(): tried this session and not compiled. Not recorded, not run."""
    a = item('a')
    player, record, prep = preparation(tmp_path, [a, item('b')], lanes=1)
    prep._add_lanes(1)
    lanes[0].tried.add(a.job)
    prep.start()
    assert running(prep) == {lanes[0]: 'b'} and Record(tmp_path).done == set()
    assert prep.progress.done == 1 and 'a' in prep.retried


def test_stopping_leaves_no_warm_up_running(tmp_path, lanes):
    player, record, prep = preparation(tmp_path, [item('a'), item('b')])
    prep.start()
    prep.stop()
    assert all(lane.stopped and lane.withdrawn for lane in lanes) and prep.state == 'stopped' and not prep.busy


def test_the_lanes_mpvs_are_told_to_quit_at_once_and_waited_for_together(tmp_path):
    """shader_warmup.stop_all: every mpv is asked to quit before any is waited for, and the wait
    is one deadline for all (the player closing with six lanes waited 9.3 s one by one)."""
    events = []

    class Process:
        def __init__(self, name):
            self.name, self.running = name, True

        def state(self):
            from PySide6.QtCore import QProcess
            return QProcess.ProcessState.Running if self.running else QProcess.ProcessState.NotRunning

        def waitForFinished(self, ms):
            events.append(('wait', self.name, ms))
            time.sleep(ms / 1000)           # none of them quits: each wait runs to its end
            return False

        def kill(self):
            events.append(('kill', self.name))
            self.running = False

    class Lane:
        def __init__(self, name):
            self.name, self.retiring = name, {}

        def withdraw(self):
            events.append(('quit', self.name))
            backend = type('Backend', (), {})()
            backend.process = Process(self.name)
            self.retiring[backend] = None

        def stop(self):
            events.append(('stop', self.name))

    shader_warmup.stop_all([Lane('a'), Lane('b'), Lane('c')], wait_ms=100)
    assert [e for e in events[:3]] == [('quit', 'a'), ('quit', 'b'), ('quit', 'c')]
    waits = [e[2] for e in events if e[0] == 'wait']
    assert len(waits) == 3 and sum(waits) <= 100 + 20       # one deadline: what is left of it
    assert [e for e in events if e[0] == 'kill'] == [('kill', 'a'), ('kill', 'b'), ('kill', 'c')]
    assert [e for e in events if e[0] == 'stop'] == [('stop', 'a'), ('stop', 'b'), ('stop', 'c')]


def test_a_retired_warm_up_goes_once_its_mpv_has_quit(tmp_path):
    """RcaWarmup.retire: withdraw() (its mpv quits in the background) and no wait; the object is
    deleted only once nothing of it is left running."""
    qapp()
    warmup = shader_warmup.RcaWarmup(None, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders')
    gone = []
    warmup.destroyed.connect(lambda: gone.append(True))
    marker = object()
    warmup.retiring[marker] = (None, None)          # an mpv still quitting
    started = time.perf_counter()
    warmup.retire()
    assert time.perf_counter() - started < 0.05
    settle()
    assert gone == []
    del warmup.retiring[marker]                     # it has exited (backend.released)
    deadline = time.monotonic() + 2
    while not gone and time.monotonic() < deadline:
        settle()
        time.sleep(0.01)
    assert gone == [True]


def test_each_lane_writes_clips_of_its_own(tmp_path):
    """10-bit SDR and HDR10 jobs of one size play the same clip: two lanes at once must not write
    or remove each other's file (measured: the second lane's mpv waited for its timeout)."""
    qapp()
    player = FakePlayer(tmp_path)
    player.rca_warmup = shader_warmup.RcaWarmup(None, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders')
    prep = prepare_screen.Preparation(player, [], lanes=3)
    lanes = [prep._lane() for _ in range(3)]
    try:
        cls = shader_warmup.PluginClass('', (), 1920, 1080, 10, (64, 64))
        clips = set()
        for lane in lanes:
            assert lane.warm is player.rca_warmup.warm
            clips.add(lane.shaders / 'warmup' / f'{lane._stem(cls)}{lane.clip_tag}{shader_warmup.PROCESS_TAG}.y4m')
        assert len(clips) == 3 and player.rca_warmup.clip_tag == ''
    finally:
        for lane in lanes:
            lane.stop()


# ---------------------------------------------------------------- the overlay


def test_the_overlay_covers_the_pages_and_says_the_step(tmp_path, lanes):
    qapp()
    pages = QStackedWidget()
    pages.resize(800, 500)
    overlay = prepare_screen.PrepareOverlay(pages)
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_NativeWindow) and not overlay.isVisible()
    overlay.cover()
    assert overlay.geometry() == pages.rect()
    player, record, prep = preparation(tmp_path, [item('a'), item('b')])
    prep.start()
    overlay.show_progress(prep)
    assert overlay.step.text() == 'Compiling Restore · a (1 of 2)'
    assert overlay.bar.value() == 0 and overlay.left.text() == ''
    for reading in (overlay.step, overlay.left):              # '(1 of 2)', minutes left
        assert reading.font().featureValue(QFont.Tag('tnum')) == 1
    skipped = []
    overlay.skipRequested.connect(lambda: skipped.append(True))
    overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    overlay.skip_button.click()
    assert skipped == [True, True]
    pages.deleteLater()


def _ring_outside(button):
    """(white on the ring's line 1 px in from the edge, white on the button's own edge 5 px in)."""
    from PySide6.QtGui import QColor
    image = button.grab().toImage()
    ratio = image.devicePixelRatio()
    middle = image.height() // 2
    white = QColor(T.FOCUS_RING).rgb()
    return (QColor(image.pixel(int(1 * ratio), middle)).rgb() == white,
            QColor(image.pixel(int(5 * ratio), middle)).rgb() == white)


def test_the_screens_buttons_ring_outside_and_keep_the_keyboard():
    """Keyboard focus rings a button 2 px outside it (never on the yellow), the button the same size;
    Tab and Shift+Tab go round the two buttons, never into the pages beneath."""
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QPushButton
    qapp()
    pages = QStackedWidget()
    pages.resize(800, 500)
    beneath = QPushButton('A row of the home page', pages)
    overlay = prepare_screen.PrepareOverlay(pages)
    overlay.cover()
    try:
        skip, other = overlay.skip_button, overlay.open_button
        size = skip.sizeHint()
        assert _ring_outside(skip) == (False, False)
        QApplication.sendEvent(skip, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
        assert _ring_outside(skip) == (True, False) and skip.sizeHint() == size
        QApplication.sendEvent(skip, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
        QApplication.sendEvent(skip, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason))
        assert _ring_outside(skip) == (False, False)
        overlay.show()
        skip.setFocus()
        seen = []
        for _ in range(3):
            assert overlay.focusNextPrevChild(True)
            seen.append(pages.focusWidget())
        assert seen == [other, skip, other] and beneath not in seen
        assert overlay.focusNextPrevChild(False) and pages.focusWidget() is skip
    finally:
        pages.deleteLater()


def test_the_overlay_follows_the_design_code_and_names():
    """Brand-free (the home page beneath carries it once), plain words, the accent on the bar's fill
    and the primary button, the bar's groove a listed contrast pair on the page's surface."""
    texts = [prepare_screen.PrepareOverlay.HEADING, prepare_screen.PrepareOverlay.WHY,
             prepare_screen.PrepareOverlay.SKIP, prepare_screen.PrepareOverlay.OPEN]
    for text in texts:
        for banned in ('Lux Acris', 'shader', 'libplacebo'):
            assert banned not in text
    # names.md's row holds the screen's words and the Playback log's reasons as the code says them
    names = Path(__file__).resolve().parents[1] / 'docs' / 'dev' / 'names.md'
    row = next(line for line in names.read_text(encoding='utf-8').splitlines() if line.startswith('| Preparation screen'))
    assert f'heading `{prepare_screen.PrepareOverlay.HEADING}`' in row
    assert f'the line beneath it `{prepare_screen.PrepareOverlay.WHY}`' in row
    for why in gpu_prepare.REASONS.values():
        assert f'`{why}`' in row, why
    pairs = {(fg, bg) for fg, bg, _ in T.CONTRAST_PAIRS}
    assert {('SEEK_TRACK', 'SURFACE_BASE'), ('ACCENT', 'SEEK_TRACK'), ('TEXT_ON_ACCENT', 'ACCENT'),
            ('TEXT_PRIMARY', 'SURFACE_BASE'), ('TEXT_SECONDARY', 'SURFACE_BASE'), ('BORDER_CONTROL', 'SURFACE_BASE'),
            ('FOCUS_RING', 'SURFACE_BASE')} <= pairs


def test_the_warm_host_sits_beneath_in_a_corner(lanes):
    qapp()
    pages = QStackedWidget()
    pages.resize(640, 360)
    host = prepare_screen.WarmHost(pages)
    assert host.geometry().getRect() == (0, 360 - 16, 16, 16)
    pages.resize(640, 400)
    QApplication.sendEvent(pages, QResizeEvent(QSize(640, 400), QSize(640, 360)))   # (sent at show otherwise)
    assert host.geometry().y() == 400 - 16
    assert host.testAttribute(Qt.WidgetAttribute.WA_NativeWindow) and host.cover.geometry().getRect() == (0, 0, 16, 16)
    QWidget(host)                       # a warm-up job's window
    settle()
    widgets = [child for child in host.children() if isinstance(child, QWidget)]
    assert widgets[-1] is host.cover    # the cover stays on top of it
    pages.deleteLater()


# ---------------------------------------------------------------- the local player
@pytest.fixture
def window(tmp_path, monkeypatch):
    """A local player whose mpv is faked, with the warm-up's cache in tmp_path and a known GPU."""
    import luxacris.backend
    from luxacris import quality_tiers
    from test_local_player import make_window
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(quality_tiers, 'rendering_adapter', lambda api, device=None: ADAPTER)
    monkeypatch.setattr(gpu_api, 'shader_compiler', lambda path=None: COMPILER)
    mpv = tmp_path / 'mpv.exe'
    mpv.write_bytes(b'mpv')
    FakeLane.made = []
    def fake_lane(prep):
        lane = FakeLane()
        lane.admit = prep.player._admit_warmup
        return lane
    monkeypatch.setattr(prepare_screen.Preparation, '_lane', fake_lane)
    # the warm-up jobs' names (their shaders' builds): 'v1', or what a test sets per class type
    names = {}
    monkeypatch.setattr(shader_warmup.RcaWarmup, 'name', lambda self, cls: names.get(type(cls).__name__, 'v1'))
    win, fake = make_window(tmp_path, monkeypatch)
    win.names = names
    win.backend.mpv_path = str(mpv)
    win.enable_rca_warmup(delay_ms=10 ** 6)
    render_packets(win, fake, monkeypatch)
    win.fake = fake
    yield win
    win.close()


def render_packets(window, fake, monkeypatch):
    # Keep mpv's public command and admission path; only the transport is fake (the player's build: set-options).
    backend = window.backend
    backend.request_id = fake.request
    backend.options_together = True
    monkeypatch.setattr(backend, 'command', type(backend).command.__get__(backend))
    def write(request, command, packet):
        args = tuple(json.loads(packet)['command'])
        fake.calls.append(args)
        fake.by_id[request] = args
        fake.request = request
    monkeypatch.setattr(backend, '_write_command', write)


def renderer_known(win, api='d3d11'):
    win.gpu_context = api
    win._prepare_decide()


def test_the_first_launch_shows_the_screen_at_once_and_prepares_when_the_gpu_is_known(window, tmp_path):
    window.enable_preparation(screen=True)
    assert window.video_covered and window.prepare_overlay.step.text() == 'Starting…'
    window._prepare_decide()                    # mpv has not named its renderer yet
    assert window.preparation is None and window.video_covered
    renderer_known(window)
    prep = window.preparation
    assert prep.state == 'compiling' and window.video_covered
    assert len(prep.lanes) == prepare_screen.lanes('d3d11') and prep.calibrations == list(prepare_screen.CALIBRATIONS)
    assert all(lane.arguments() == window.preparation_arguments(prep.running[lane].kind) for lane in prep.running)
    assert window.prepare_overlay.step.text().startswith('Compiling Picture · 1080p SDR (1 of ')
    record = Record(tmp_path / 'gpu')
    assert record.data['fingerprint']['api'] == 'd3d11' and record.data['fingerprint']['driver'] == ADAPTER[3]
    assert record.data['fingerprint']['compiler'] == COMPILER


@pytest.mark.parametrize('ships', [{'clean'}, {'clean', 'streamed'}, {'clean', 'streamed', 'max'}])
def test_every_double_model_the_build_ships_is_prepared(window, monkeypatch, ships):
    """Double Stream (opt-in) is prepared like the other models once its weights ship (b.json): every
    bucket and kind, in the background unless it is the chosen model. Double Max only where it runs
    (matrix cores; not on Direct3D 11)."""
    from luxacris import doubler
    from luxacris.config import DOUBLER_STREAM
    monkeypatch.setattr(doubler, 'shipped', lambda model: model in ships)
    context = window._prepare_context({'api': 'd3d11'})
    assert context.double_models == tuple(m for m in ('clean', 'streamed') if m in ships)
    assert context.double == 'clean'
    keys = {item.key: item for item in plan(context)}
    streamed = [item for key, item in keys.items() if key.startswith('double-streamed-')]
    assert len(streamed) == (12 if 'streamed' in ships else 0)      # 4 kinds x 3 buckets
    assert not any(item.screen for item in streamed)
    if 'streamed' in ships:
        assert keys['double-streamed-sdr8-1080p'].job[0] == doubler.WarmClass('streamed', 1920, 1088, 8, False)
        assert keys['double-streamed-sdr8-1080p'].step == 'Double Stream · 1080p SDR'
        window.rescale_policy = window.rescale_policy._replace(double=DOUBLER_STREAM)
        assert window._prepare_context({'api': 'd3d11'}).double == 'streamed'


def test_an_unsupported_renderer_hides_the_screen_at_once(window):
    """OpenGL (or no Vulkan device): nothing is prepared, and the screen does not wait 30 s."""
    notes = []
    window.backend.note = notes.append
    window.enable_preparation(screen=True)
    assert window.video_covered
    renderer_known(window, 'win')            # mpv's OpenGL context
    assert not window.video_covered and window.preparation is None and not window._prepare_timer.isActive()
    assert notes == ['Player: preparing for this GPU: mpv renders with opengl, which is not prepared; '
                     'nothing is prepared this session']


def test_no_vulkan_device_hides_the_screen_at_once(window, monkeypatch):
    from luxacris import matrix_cores, quality_tiers
    monkeypatch.setattr(matrix_cores, 'device', lambda: None)
    monkeypatch.setattr(quality_tiers, 'rendering_adapter', lambda api, device=None: None)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    assert not window.video_covered and window.preparation is None and not window._prepare_timer.isActive()


def test_a_second_window_leaves_the_preparation_to_the_first(window, tmp_path):
    other = gpu_prepare.Lock(tmp_path / 'gpu')
    assert other.acquire()                          # the first window holds it
    try:
        notes = []
        window.backend.note = notes.append
        window.enable_preparation(screen=True)
        assert not window.video_covered             # no screen in this window
        renderer_known(window)
        assert window.preparation is None and 'waiting for another player window' in notes[-1]
        renderer_known(window)
        assert len(notes) == 1
        assert Record(tmp_path / 'gpu').data == {}  # nor a record written
    finally:
        other.release()


def test_the_lanes_get_the_output_options_of_their_kind_of_video(window):
    args = window.preparation_arguments('sdr8')
    assert any(arg.startswith('--scale=') for arg in args) and '--sigmoid-upscaling=yes' in args
    assert not any(arg.startswith(('--vf', '--glsl-shaders', '--deinterlace')) for arg in args)


def test_continue_in_the_background_and_esc_hide_the_screen(window):
    window.enable_preparation(screen=True)
    renderer_known(window)
    window.escape()
    assert not window.video_covered and window.preparation.state == 'background'
    assert window.preparation.calibrations == [] and len(window.preparation.lanes) == 1


def test_a_video_opened_during_the_screen_plays_and_the_preparation_steps_aside(window, tmp_path):
    from test_local_player import load
    video = tmp_path / 'film.mkv'
    video.write_bytes(b'x' * 100)
    window.enable_preparation(screen=True)
    renderer_known(window)
    load(window, window.fake, video)
    assert not window.video_covered and not window.home_visible()
    assert window.preparation is None and not window.preparation_may_run()
    assert any(call[:2] == ('loadfile', str(video)) for call in window.fake.calls)
    window.close_file()                         # back home: the background lane goes on
    assert window.preparation_may_run()
    renderer_known(window)
    settle()
    assert len(window.preparation.running) == 1


def test_a_video_opened_at_launch_is_prepared_for_in_the_background(window):
    window.enable_preparation(screen=False)
    assert not window.video_covered
    renderer_known(window)
    assert window.preparation.state == 'background' and not window.video_covered
    assert window.preparation.calibrations == []


# ---------------------------------------------------------------- the matrix cores' check before the plan
# what a check of both plugins measured (matrix_check.Verdict.numbers)
CHECKED = {'restore': {'plain_ms': 1.4, 'matrix_ms': 0.8, 'mean': 0.001, 'max': 1},
           'double': {'plain_ms': 11.0, 'matrix_ms': 6.0, 'mean': 0.0, 'max': 0}}


class FakeRunner(QObject):
    """matrix_check.Runner without a thread or mpv: the test ends the check with finish(verdict)."""
    finished = Signal(object)
    made = []

    def __init__(self, parent, mpv, device=None):
        super().__init__(parent)
        self.mpv, self.device, self.started, self.cancelled = mpv, device, False, False
        FakeRunner.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        from luxacris import matrix_check
        self.cancelled = True
        self.finish(matrix_check.Verdict(matrix_check.UNKNOWN, matrix_check.CANCELLED))

    def finish(self, verdict):
        self.renderer.close()
        self.finished.emit(verdict)


@pytest.fixture
def checking(window, monkeypatch):
    """The local player on a GPU that is due for the matrix cores' check (on by its name, its driver named),
    with the check's runner faked."""
    from luxacris import matrix_check, matrix_cores
    gpu = matrix_cores.Device('NVIDIA GeForce RTX 4070', matrix_cores.NVIDIA, 0x2786, True, True,
                              ((16, 16, 16, 0, 0, 1, 1, 3),), 'vulkan', 2400)
    monkeypatch.setattr(matrix_cores, 'device', lambda: gpu)
    monkeypatch.setattr(matrix_check, 'ENABLED', True)
    FakeRunner.made = []
    monkeypatch.setattr(matrix_check, 'Runner', FakeRunner)
    window.gpu = gpu
    window.notes = []
    window.backend.note = window.notes.append
    return window


def test_the_matrix_cores_are_checked_before_anything_is_planned(checking, tmp_path):
    from luxacris import matrix_check, matrix_cores
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    assert runner.started and runner.mpv == window.backend.mpv_path
    assert runner.device is window.gpu          # the check holds its runs to the GPU the verdict is kept for
    assert window.preparation is None and window.video_covered
    assert window.prepare_overlay.step.text() == "Checking this GPU's matrix cores…"
    assert window.notes == ["Player: matrix cores: checking their picture and time against the plain passes'"]
    runner.finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert window._matrix_runner is None
    assert window.notes[1] == ('Player: matrix cores: in use on this GPU (Restore 0.80 ms against 1.40 ms, '
                               'pictures up to 1 of 255 apart; Double 6.00 ms against 11.00 ms, pictures up to 0 of '
                               '255 apart)')
    assert window.preparation is not None and window.preparation.state == 'compiling'
    assert any(item.key.startswith('restore-sdr8-1080p-mma') for item in window.preparation.items)
    row = matrix_check.Store(tmp_path / 'gpu').row(window.gpu)
    assert row['state'] == matrix_check.OK
    # kept for this build of the player: its version and its mpv
    from luxacris import quality_tiers, release_check
    assert row['build'] == f'{release_check.running_version()} · {quality_tiers.binary(window.backend.mpv_path)}'
    assert row['build'].split(' · ')[1].startswith('mpv') and release_check.running_version() != 'unknown'
    assert matrix_cores.decide('winvk') == (True, '')
    # once: neither again this session nor at the next launch with this driver and build
    window._prepare_decide()
    assert len(FakeRunner.made) == 1 and not window._matrix_store().due(window.gpu)
    assert window.prepare_overlay.step.text() != "Checking this GPU's matrix cores…"


def test_the_check_ends_with_the_screen_saying_starting_again(checking, monkeypatch):
    """The plan's items are named off the GUI thread: the screen does not go on saying it checks."""
    from luxacris import matrix_check
    window = checking
    said = []
    monkeypatch.setattr(window, '_prepare_plan', lambda fingerprint: said.append(window.prepare_overlay.step.text()))
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert said == ['Starting…']


@pytest.mark.parametrize('new', ['driver', 'build'])
def test_a_new_driver_shows_its_screen_before_the_check_and_a_new_build_checks_without_one(checking, tmp_path,
                                                                                         monkeypatch, new):
    """A GPU prepared before, its matrix cores found sound. A new driver: the preparation will show its screen,
    so it shows before the check, not ten seconds later over the home page. A new version of the player with
    the same driver and mpv: the check runs again, and no screen shows for it."""
    import dataclasses
    from luxacris import matrix_check, matrix_cores, quality_tiers, release_check
    window = checking
    record = Record(tmp_path / 'gpu')
    record.start(fingerprint('vulkan', ADAPTER, quality_tiers.binary(window.backend.mpv_path), COMPILER))
    record.finish(gpu_prepare.DONE, objects=1)
    (tmp_path / 'gpu' / 'shader_0001').write_bytes(b'x')
    window._matrix_store().save(window.gpu, matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert not window._matrix_store().due(window.gpu)
    if new == 'driver':
        monkeypatch.setattr(quality_tiers, 'rendering_adapter', lambda api, device=None: ADAPTER[:3] + ('33.0.1',))
        gpu = dataclasses.replace(window.gpu, driver=2500)
        monkeypatch.setattr(matrix_cores, 'device', lambda: gpu)
    else:
        monkeypatch.setattr(release_check, 'running_version', lambda: '9.9.9')
    window.enable_preparation(screen=True)
    assert not window.video_covered
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    assert window.video_covered is (new == 'driver') and window.preparation is None
    if new == 'driver':
        assert window.prepare_overlay.step.text() == "Checking this GPU's matrix cores…"
    runner.finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert window.video_covered is (new == 'driver')
    assert window.preparation.state == ('compiling' if new == 'driver' else 'background')


def test_continue_in_the_background_before_the_check_keeps_the_screen_away(checking, tmp_path, monkeypatch):
    """Esc while the renderer was starting: the check runs beneath, and brings no screen back."""
    window = checking
    window.enable_preparation(screen=True)
    window.escape()
    renderer_known(window, 'winvk')
    assert len(FakeRunner.made) == 1 and not window.video_covered
    from luxacris import matrix_check
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert Record(window.rca_warmup.cache).data['state'] == gpu_prepare.BACKGROUND


@pytest.mark.parametrize('state, why', [('differs', "in Restore their picture differs from the plain passes'"),
                                        ('failed', 'in Restore they did not get through the check')])
def test_matrix_cores_that_fail_the_check_are_not_used_and_the_plain_variants_are_prepared(checking, tmp_path, state,
                                                                                         why):
    from luxacris import matrix_check, matrix_cores
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    FakeRunner.made[0].finish(matrix_check.Verdict(state, 'Restore: the numbers', {}, 'restore'))
    assert window.notes[1] == f'Player: matrix cores: not used on this GPU: {why} (Restore: the numbers)'
    for plugin in ('', 'restore', 'double'):        # the GPU's verdict: every plugin's
        assert matrix_cores.decide('winvk', plugin) == (False, f'not used on this GPU: {why}')
    keys = [item.key for item in window.preparation.items]
    assert not any('-mma' in key for key in keys) and any(key.startswith('restore-sdr8-1080p@') for key in keys)
    assert not any(key.startswith('double-max-') for key in keys)      # Double Max runs on matrix cores only
    assert not window._rca_mma() and window._rca_path() == f'without matrix cores (not used on this GPU: {why}) · '
    assert not window._doubler_mma() and not window._doubler_mma('max')
    assert window._matrix_only_off() == f'off · Double Max needs matrix cores (not used on this GPU: {why})'
    assert matrix_check.Store(tmp_path / 'gpu').row(window.gpu)['state'] == state


@pytest.mark.parametrize('plugin', ['restore', 'double'])
def test_matrix_passes_slower_in_one_plugin_stay_in_use_in_the_other_and_in_double_max(checking, tmp_path, plugin):
    """Time is one plugin's fact. The plugin whose matrix passes were slower gets its plain ones; the other
    keeps its matrix passes, and so does Double Max, which has no plain passes to run instead."""
    from luxacris import doubler, matrix_check, matrix_cores
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    label = {'restore': 'Restore', 'double': 'Double'}[plugin]
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, f'{label}: the numbers', CHECKED, slower=(plugin,)))
    assert window.notes[1] == (f'Player: matrix cores: in use on this GPU, but not in {label}, where they are slower '
                               'than the plain passes (Restore 0.80 ms against 1.40 ms, pictures up to 1 of 255 apart; '
                               'Double 6.00 ms against 11.00 ms, pictures up to 0 of 255 apart)')
    why = f'not used on this GPU: in {label} they are slower than the plain passes here'
    assert matrix_cores.decide('winvk') == (True, '') and matrix_cores.decide('winvk', plugin) == (False, why)
    restore, double = plugin != 'restore', plugin != 'double'
    assert bool(window._rca_mma()) is restore and bool(window._doubler_mma()) is double
    assert window._rca_path() == ('' if restore else f'without matrix cores ({why}) · ')
    assert window._doubler_path() == ('' if double else f'without matrix cores ({why})')
    assert window._doubler_mma('max') and window._matrix_only_off() == '' and window._double_max_note() == ''
    keys = [item.key for item in window.preparation.items]
    assert any(key.startswith('restore-sdr8-1080p-mma') for key in keys) is restore
    assert any(key.startswith('restore-sdr8-1080p@') for key in keys) is not restore
    movie = [key for key in keys if key.startswith('double-clean-')]
    assert movie and all(('-mma' in key) is double for key in movie)
    assert doubler.shipped('max') and [key for key in keys if key.startswith('double-max-')]
    assert all('-mma' in key for key in keys if key.startswith('double-max-'))
    row = matrix_check.Store(tmp_path / 'gpu').row(window.gpu)
    assert row['state'] == matrix_check.OK and row['slower'] == [plugin] and not window._matrix_store().due(window.gpu)


def test_a_check_that_could_not_tell_changes_nothing_and_is_tried_at_a_later_launch(checking, tmp_path):
    """What an earlier build found (Restore's matrix passes slower) goes on deciding."""
    from luxacris import matrix_check, matrix_cores
    window = checking
    matrix_check.Store(tmp_path / 'gpu', '0.9.0 · mpv.exe:1:1').save(
        window.gpu, matrix_check.Verdict(matrix_check.OK, 'Restore: …', CHECKED, slower=('restore',)))
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.UNKNOWN, 'the test clip is missing'))
    assert window.notes[1] == "Player: matrix cores: not checked (the test clip is missing)"
    assert matrix_cores.decide('winvk') == (True, '') and window.preparation is not None
    assert matrix_cores.decide('winvk', 'restore')[0] is False
    assert window._matrix_store().due(window.gpu)
    window._prepare_decide()                    # still due, but once a session
    assert len(FakeRunner.made) == 1


@pytest.mark.parametrize('verdict', ['differs', 'slower', 'on'])
def test_a_verdict_that_changes_the_passes_beside_a_playing_video_applies_the_picture_again(checking, tmp_path,
                                                                                          verdict):
    """A video opened as the check ended: its picture is applied again with the plain passes (the verdict
    of a check that is not cancelled in time), or with the matrix passes where an earlier build's verdict had
    turned them off. A verdict that keeps the matrix cores applies nothing."""
    from luxacris import matrix_check
    window = checking
    if verdict == 'on':
        matrix_check.Store(tmp_path / 'gpu', '0.9.0 · mpv.exe:1:1').save(
            window.gpu, matrix_check.Verdict(matrix_check.DIFFERS, 'Restore: …', {}, 'restore'))
    applied = []
    window.apply_picture = lambda *args, **kwargs: applied.append(args)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    window.loaded = True
    FakeRunner.made[0].finish({'differs': matrix_check.Verdict(matrix_check.DIFFERS, 'Restore: …', {}, 'restore'),
                               'slower': matrix_check.Verdict(matrix_check.OK, 'Double: …', CHECKED, slower=('double',)),
                               'on': matrix_check.Verdict(matrix_check.OK, '', CHECKED)}[verdict])
    assert len(applied) == 1
    window.loaded = False


def test_a_verdict_that_keeps_the_matrix_cores_applies_no_picture(checking):
    from luxacris import matrix_check
    window = checking
    applied = []
    window.apply_picture = lambda *args, **kwargs: applied.append(args)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    window.loaded = True
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK))
    assert applied == []
    window.loaded = False


VIDEOS = {'video': ('local_path', 'film.mkv'), 'stream': ('stream_url', 'https://example.org/live.m3u8'),
          'loading': ('loading', True), 'loaded': ('loaded', True)}


@pytest.mark.parametrize('case', ['d3d11', 'not due', 'off', 'opening', 'denied', *VIDEOS])
def test_no_check_on_another_api_with_a_video_open_or_where_none_is_due(checking, tmp_path, monkeypatch, case):
    from luxacris import matrix_check
    window = checking
    video = case in VIDEOS or case == 'opening'
    if case in VIDEOS:
        monkeypatch.setattr(window, VIDEOS[case][0], VIDEOS[case][1])
    elif case == 'opening':
        # a file asked for before the renderer was known: its open is still being looked at (local_open)
        monkeypatch.setattr(window._opener, 'pending', ('video', None, None, 'video', None))
    elif case == 'not due':
        window._matrix_store().save(window.gpu, matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    elif case == 'off':
        monkeypatch.setattr(matrix_check, 'ENABLED', False)
    elif case == 'denied':
        # denied all through the preparation's one reading: no check begins on a reading that read nothing
        read, reads = Path.read_text, []

        def denied(self, *args, **kwargs):
            if self.name == matrix_check.STORE_NAME:
                reads.append(self)
                if len(reads) <= matrix_check.READ_TRIES:
                    raise PermissionError(13, 'The process cannot access the file')
            return read(self, *args, **kwargs)
        monkeypatch.setattr(Path, 'read_text', denied)
    monkeypatch.setattr(window, 'apply_picture', lambda *args, **kwargs: None)
    window.enable_preparation(screen=not video)
    renderer_known(window, 'd3d11' if case == 'd3d11' else 'winvk')
    assert FakeRunner.made == [] and (window.preparation is None) is video and window._matrix_runner is None
    if video:
        # left to a later launch: nothing is stored, and the session may still check
        assert window._matrix_checking is None and window._matrix_store().due(window.gpu)


def test_the_plan_waits_for_the_check_and_is_made_for_the_renderer_as_it_is_then(checking, tmp_path):
    """Asked again while the check runs, the preparation plans nothing; and where mpv renders with Direct3D 11
    by the time the verdict arrives, the plan and its record are Direct3D 11's."""
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    window._prepare_decide()
    assert len(FakeRunner.made) == 1 and window.preparation is None
    assert not Record(tmp_path / 'gpu').data.get('fingerprint')
    window.gpu_context = 'd3d11'
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert window.preparation is not None and Record(tmp_path / 'gpu').data['fingerprint']['api'] == 'd3d11'
    assert not any('-mma' in item.key for item in window.preparation.items)
    assert matrix_check.Store(tmp_path / 'gpu').row(window.gpu)['state'] == matrix_check.OK    # kept all the same


def test_a_renderer_not_known_when_the_verdict_arrives_is_asked_for_again(checking):
    """However long the check took: the wait for the renderer counts from the verdict, not from the launch."""
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    assert not window._prepare_timer.isActive()
    window.gpu_context = None                   # mpv restarts: no renderer for now
    window._prepare_since -= window.PREPARE_WAIT_S + 5      # the check ran past the wait
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert window.preparation is None and window._prepare_timer.isActive()
    assert not any('nothing is prepared' in note for note in window.notes)
    renderer_known(window, 'winvk')
    assert window.preparation is not None and not window._prepare_timer.isActive() and len(FakeRunner.made) == 1


def test_a_renderer_that_stays_unknown_after_the_verdict_ends_the_wait(checking):
    """The positive control of the test above: the wait still ends."""
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    window.gpu_context = None
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    window._prepare_since -= window.PREPARE_WAIT_S + 5
    window._prepare_decide()
    assert window.preparation is None and not window._prepare_timer.isActive()
    assert window.notes[-1] == ('Player: preparing for this GPU: the renderer or its GPU is not known; nothing is '
                                'prepared this session')


def test_nothing_is_decided_while_mpv_is_being_started_again(checking, monkeypatch):
    """mpv restarts (a setting that needs it): the renderer still named is the old mpv's. Neither the check nor
    the plan begins until the new one names its own."""
    window = checking
    monkeypatch.setattr(window, 'restart_pending', True)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    assert FakeRunner.made == [] and window.preparation is None and window._prepare_timer.isActive()
    assert window.notes == []
    monkeypatch.setattr(window, 'restart_pending', False)
    window._prepare_decide()
    assert len(FakeRunner.made) == 1 and not window._prepare_timer.isActive()


@pytest.mark.parametrize('names, checks', [('winvk', 1), ('d3d11', 0)])
def test_a_restarted_mpv_names_its_renderer_before_anything_is_decided(checking, monkeypatch, names, checks):
    """The new mpv connects before it has a renderer: the one still known is the old mpv's. Neither the check
    nor the plan begins on that word; they wait for the new mpv's own, also where it is the same renderer."""
    window = checking
    window.gpu_context = 'winvk'
    monkeypatch.setattr(window, 'restart_pending', True)
    window.enable_preparation(screen=False)
    window._ready()
    assert not window.restart_pending and window.gpu_context == 'winvk'
    window._prepare_decide()
    window._gpu_context_changed(None)           # asked before the new mpv has made its renderer
    window._prepare_decide()
    assert FakeRunner.made == [] and window.preparation is None and window._prepare_timer.isActive()
    window._gpu_context_changed(names)
    window._prepare_decide()
    assert window.gpu_context == names and len(FakeRunner.made) == checks
    assert (window.preparation is None) is bool(checks) and not window._prepare_timer.isActive()


@pytest.mark.parametrize('waiting', ['restart_pending', '_renderer_awaited'])
def test_the_wait_for_the_renderer_ends_while_mpv_is_being_started_again_too(checking, monkeypatch, waiting):
    """An mpv that never comes back does not keep the preparation waiting for ever."""
    window = checking
    monkeypatch.setattr(window, waiting, True)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    assert window._prepare_timer.isActive() and window.notes == []
    window._prepare_since -= window.PREPARE_WAIT_S + 5
    window._prepare_decide()
    assert not window._prepare_timer.isActive() and not window.video_covered and FakeRunner.made == []
    assert window.notes == ['Player: preparing for this GPU: the renderer or its GPU is not known; nothing is '
                            'prepared this session']


def test_the_verdict_is_kept_for_the_build_the_check_began_with(checking, tmp_path):
    """mpv replaced while the check ran (an update beside a running player): the verdict is of the mpv that
    was measured, and the new one is checked at a later launch."""
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    began = window._matrix_store().build
    newer = tmp_path / 'newer' / 'mpv.exe'
    newer.parent.mkdir()
    newer.write_bytes(b'x' * 4321)
    window.backend.mpv_path = str(newer)
    assert window._matrix_store().build != began
    FakeRunner.made[0].finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert matrix_check.Store(tmp_path / 'gpu').row(window.gpu)['build'] == began
    assert window._matrix_store().due(window.gpu) and not window._matrix_store(began).due(window.gpu)


@pytest.mark.parametrize('state, playing, applied', [('differs', True, 1), ('differs', False, 0), ('ok', True, 0),
                                                     ('slower', True, 1), ('slower', False, 0)])
def test_a_verdict_another_player_kept_meanwhile_decides(checking, tmp_path, monkeypatch, state, playing, applied):
    """Two players started together: this one read the kept verdicts before the other had checked. Its
    preparation reads them again: no second check, the variants that run are planned, and a video already
    playing gets its picture again where the passes changed."""
    from luxacris import matrix_check, matrix_cores
    window = checking
    calls = []
    monkeypatch.setattr(window, 'apply_picture', lambda *args, **kwargs: calls.append(args))
    assert matrix_cores.decide('winvk') == (True, '')
    verdict = {'differs': matrix_check.Verdict(matrix_check.DIFFERS, 'Restore: …', CHECKED, 'restore'),
               'slower': matrix_check.Verdict(matrix_check.OK, 'Restore: …', CHECKED, slower=('restore',)),
               'ok': matrix_check.Verdict(matrix_check.OK, '', CHECKED)}[state]
    window._matrix_store().save(window.gpu, verdict)
    monkeypatch.setattr(window, 'loaded', playing)
    window.enable_preparation(screen=False)
    renderer_known(window, 'winvk')
    assert FakeRunner.made == [] and len(calls) == applied
    assert matrix_cores.decide('winvk')[0] is (state != 'differs')
    assert matrix_cores.decide('winvk', 'restore')[0] is (state == 'ok')
    if playing:
        assert window.preparation is None
        window.loaded = False
        window._playback_state_changed()
        window._prepare_decide()
    keys = [item.key for item in window.preparation.items]
    assert any(key.startswith('restore-') and '-mma' in key for key in keys) is (state == 'ok')
    assert any('-mma' in key for key in keys) is (state != 'differs')


def test_a_video_opened_during_the_check_ends_it_and_plays(checking, tmp_path):
    from luxacris import matrix_check
    from test_local_player import load
    window = checking
    video = tmp_path / 'film.mkv'
    video.write_bytes(b'x' * 100)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    load(window, window.fake, video)
    assert runner.cancelled and not window.video_covered
    assert any(call[:2] == ('loadfile', str(video)) for call in window.fake.calls)
    runner.finish(matrix_check.Verdict(matrix_check.UNKNOWN, matrix_check.CANCELLED))
    # Nothing from an interrupted check is saved or run beside the film.
    assert not (tmp_path / 'gpu' / matrix_check.STORE_NAME).exists()
    assert window.preparation is None and len(FakeRunner.made) == 1


def test_a_video_opened_after_continue_in_the_background_ends_the_check_too(checking, tmp_path):
    """The screen is gone (Esc) and the check goes on beneath: a video opened then still ends it."""
    from test_local_player import load
    window = checking
    video = tmp_path / 'film.mkv'
    video.write_bytes(b'x' * 100)
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    window.escape()
    assert not window.video_covered and not runner.cancelled
    load(window, window.fake, video)
    assert runner.cancelled


def test_continue_in_the_background_lets_the_check_go_on(checking):
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    window.escape()
    assert not window.video_covered and not runner.cancelled and window._matrix_runner is runner
    runner.finish(matrix_check.Verdict(matrix_check.OK))
    assert window.preparation.state == 'background'


def test_closing_the_player_ends_the_check(checking, tmp_path):
    from luxacris import matrix_check
    window = checking
    window.enable_preparation(screen=True)
    renderer_known(window, 'winvk')
    runner, = FakeRunner.made
    window.close()
    assert runner.cancelled
    runner.finish(matrix_check.Verdict(matrix_check.DIFFERS, 'Restore: late', {}, 'restore'))   # after the close
    assert window.preparation is None and not (tmp_path / 'gpu' / matrix_check.STORE_NAME).exists()


@pytest.mark.parametrize('found', ['differs', 'slower'])
def test_a_player_starts_with_what_an_earlier_check_found(tmp_path, monkeypatch, found):
    """Both players read the stored verdicts as they start (PlayerWindow.__init__): matrix cores that failed
    the check are off from the first picture, not only after the local player's preparation; and so are one
    plugin's matrix passes that were slower."""
    import luxacris.backend
    from luxacris import matrix_check, matrix_cores
    from test_local_player import make_window
    gpu = matrix_cores.Device('NVIDIA GeForce RTX 4070', matrix_cores.NVIDIA, 0x2786, True, True,
                              ((16, 16, 16, 0, 0, 1, 1, 3),), 'vulkan', 2400)
    monkeypatch.setattr(matrix_cores, 'device', lambda: gpu)
    monkeypatch.setattr(matrix_check, 'ENABLED', True)
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    matrix_check.Store(tmp_path / 'gpu').save(
        gpu, matrix_check.Verdict(matrix_check.DIFFERS, 'Restore: …', {}, 'restore') if found == 'differs' else
        matrix_check.Verdict(matrix_check.OK, 'Restore: …', CHECKED, slower=('restore',)))
    assert matrix_cores.decide('winvk', 'restore') == (True, '')
    win, _ = make_window(tmp_path, monkeypatch)
    try:
        why = ("in Restore their picture differs from the plain passes'" if found == 'differs' else
               'in Restore they are slower than the plain passes here')
        assert matrix_cores.decide('winvk', 'restore') == (False, f'not used on this GPU: {why}')
        assert matrix_cores.decide('winvk', 'double')[0] is (found == 'slower')
        assert matrix_cores.decide('winvk')[0] is (found == 'slower')
    finally:
        win.close()


def test_the_next_launch_shows_nothing_and_prepares_only_what_is_left(window, tmp_path):
    window.enable_preparation(screen=True)
    renderer_known(window)
    first = window.preparation
    done = [item.key for item in first.items[:5]]
    record = Record(tmp_path / 'gpu')
    for key in done:
        record.item(key)
    record.item(first.items[5].key, 'sharpen:x.glsl:sdr', shader_warmup.SHADER)
    assert all(key.endswith('@v1') for key in done)        # keyed by their shaders' builds
    record.finish(gpu_prepare.BACKGROUND, objects=12)
    first.stop()
    (tmp_path / 'gpu').mkdir(exist_ok=True)
    (tmp_path / 'gpu' / 'shader_0001').write_bytes(b'x')
    window.preparation = None
    window.prepare_overlay = None
    window.enable_preparation(screen=True)
    assert not window.video_covered             # a record exists: decided once the GPU is known
    renderer_known(window)
    assert not window.video_covered and window.preparation.state == 'background'
    assert not {item.key for item in window.preparation.items} & set(done + [first.items[5].key])
    assert window._prepared_failed == {'sharpen:x.glsl:sdr': shader_warmup.SHADER}


def test_an_interrupted_preparation_keeps_what_did_not_compile_off(window, tmp_path):
    """The player closed during the screen (state ''): the failures recorded so far still count."""
    from luxacris import quality_tiers
    record = Record(tmp_path / 'gpu')
    record.start(fingerprint('d3d11', ADAPTER, quality_tiers.binary(window.backend.mpv_path), COMPILER))
    record.item('restore-sdr8-1080p@v1', 'restore:x:sdr@v1', shader_warmup.SHADER)
    window.enable_preparation(screen=True)
    renderer_known(window)
    assert window._prepared_failed == {'restore:x:sdr@v1': shader_warmup.SHADER}
    assert window.video_covered                     # and it shows again


def test_an_updated_shader_is_prepared_again_and_its_old_failure_does_not_count(window, tmp_path):
    """An app update with new Restore weights (another shader name): only Restore's items are
    prepared again, and what did not compile in the old build does not keep the new one off."""
    window.enable_preparation(screen=True)
    renderer_known(window)
    first = window.preparation
    restore = [item for item in first.items if item.group == 'restore']
    cls, source = restore[0].job
    old = gpu_prepare.signature('restore', cls, source, window._prepared_name(cls))
    record = Record(tmp_path / 'gpu')
    for item in first.items:
        record.item(item.key, old if item is restore[0] else None, shader_warmup.SHADER if item is restore[0] else '')
    record.finish(gpu_prepare.DONE, objects=12)
    first.stop()
    (tmp_path / 'gpu' / 'shader_0001').write_bytes(b'x')
    # the next launch, of the updated app: Restore's shaders have new names
    window.preparation = window.prepare_overlay = None
    window._prepared_failed = {}
    window.rca_warmup._stems.clear()
    window.names[type(cls).__name__] = 'v2'
    window.enable_preparation(screen=True)
    renderer_known(window)
    again = window.preparation
    assert again.state == 'background' and not window.video_covered         # no screen for an update
    assert {item.group for item in again.items} == {'restore'}
    assert {item.key.split('@')[0] for item in again.items} == {item.key.split('@')[0] for item in restore}
    assert old in window._prepared_failed                                   # recorded for this GPU...
    assert gpu_prepare.signature('restore', cls, source, window._prepared_name(cls)) not in window._prepared_failed
    assert window._prepared_name(cls) == 'v2'                                # ...but not this build's


def test_a_new_driver_shows_the_screen_again(window, tmp_path, monkeypatch):
    from luxacris import quality_tiers
    record = Record(tmp_path / 'gpu')
    record.start(fingerprint('d3d11', ADAPTER, quality_tiers.binary(window.backend.mpv_path), COMPILER))
    record.finish(gpu_prepare.DONE, objects=1)
    (tmp_path / 'gpu' / 'shader_0001').write_bytes(b'x')
    monkeypatch.setattr(quality_tiers, 'rendering_adapter', lambda api, device=None: ADAPTER[:3] + ('33.0.1',))
    window.enable_preparation(screen=True)
    assert not window.video_covered
    renderer_known(window)
    assert window.video_covered and window.preparation.state == 'compiling'


@pytest.mark.parametrize('api, recorded, why', [
    ('d3d11', True, 'another Direct3D shader compiler'),
    ('d3d11', False, 'the Direct3D shader compiler was not recorded'),
    ('vulkan', True, ''),
])
def test_a_windows_update_of_the_shader_compiler_shows_the_screen_again_on_direct3d_11(window, tmp_path, monkeypatch,
                                                                                      api, recorded, why):
    """The same GPU, driver and mpv build after a Windows update that replaced the Direct3D shader compiler: on
    Direct3D 11 every cached program is unused (libplacebo keys them by its version), so the screen shows again
    and the Playback log says why, also for a record from before the compiler was recorded; Vulkan's programs do
    not follow it."""
    from luxacris import matrix_cores, quality_tiers
    monkeypatch.setattr(matrix_cores, 'device', lambda: matrix_cores.Device('Example GPU', 0x1234, 0x5678))
    record = Record(tmp_path / 'gpu')
    made = fingerprint(api, ADAPTER, quality_tiers.binary(window.backend.mpv_path), COMPILER)
    if not recorded:
        del made['compiler']
    record.start(made)
    record.finish(gpu_prepare.DONE, objects=1)
    (tmp_path / 'gpu' / 'shader_0001').write_bytes(b'x')
    monkeypatch.setattr(gpu_api, 'shader_compiler', lambda path=None: '10.0.26100.2')
    notes = []
    window.backend.note = notes.append
    window.enable_preparation(screen=True)
    renderer_known(window, 'd3d11' if api == 'd3d11' else 'winvk')
    if not why:
        assert not window.video_covered and window.preparation.state == 'background'
        return
    assert window.video_covered and window.preparation.state == 'compiling'
    assert any(note.startswith(f'Player: preparing for this GPU ({why}): ') for note in notes), notes
    assert Record(tmp_path / 'gpu').data['fingerprint']['compiler'] == '10.0.26100.2'


def test_a_calibration_clip_plays_quietly_beneath_the_screen(window):
    window.enable_preparation(screen=True)
    calibration = prepare_screen.CALIBRATIONS[0]
    assert window.can_calibrate()
    results = []
    window.calibrate(calibration, results.append)
    [load] = [call for call in window.fake.calls if call[0] == 'loadfile']
    assert load[1] == str(calibration.path) and calibration.path.parent.name == 'calibration'
    assert load[4]['loop-file'] == 'inf' and load[4]['aid'] == 'no' and load[4]['sid'] == 'no'
    assert window.local_path == '' and not window.home_visible() and window.calibrating()
    window._event({'event': 'file-loaded'})          # the clip has no path of its own: still loaded
    assert window.loaded
    window.end_calibration(True)
    assert results == [True] and window.home_visible() and window._calibration is None
    assert not window.loaded and window.local_path == ''


def test_close_file_during_calibration_moves_on_to_the_next_clip(window):
    first, second = prepare_screen.CALIBRATIONS[:2]
    prep = window.preparation = prepare_screen.Preparation(window, [], [first, second])
    prep.start()
    window._event({'event': 'file-loaded'})
    window.key_action(Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)()

    assert prep.measured == [(first, False)]
    assert not window.calibrating() and not window.loaded and window.closes == 1
    assert window.fake.named('stop') == [('stop',)]
    settle()
    assert window.fake.named('loadfile')[-1][1] == str(second.path)


def rates_known(window):
    """What a playing clip makes known: its rate, the display's (one refresh a frame), and that mpv renews its
    redraw list (FitMixin._redraw_live): a reading counts at the output stages' renders then."""
    window.video_fps = window.display_fps = 60.0
    window._redraw_live = True


def test_a_calibration_waits_while_the_renders_a_frame_pays_are_not_known(window, monkeypatch):
    """Under display sync a cost counts at the output stages' renders a new frame pays: while the clip's or the
    display's rate is not known no cached cost ends the clip, and while mpv's redraw list is not known no reading is
    taken; the Playback log's line counts each of those stretches apart, not as measurable time."""
    from luxacris import quality_tiers
    monkeypatch.setattr(window, '_tier_held', lambda: '')      # nothing holds Fit to this GPU (the picture shown)
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._calibration_poll()
    window._calibration_poll()
    assert results == [] and window._calibration is not None        # the cached cost does not count
    assert set(window._calibration_spent) == {"the frame rate or the display's rate not known"}
    window._tier_key = 'other'                       # a chain not measured yet: the clip plays on
    window.video_fps = window.display_fps = 60.0
    window._calibration_poll()
    assert results == [] and "the repeated renders not known yet" in window._calibration_spent
    assert "measurable" not in window._calibration_spent
    window._redraw_live = True
    window._calibration_poll()
    assert results == [] and "measurable" in window._calibration_spent
    quality_tiers.cache().put('other', quality_tiers.Costs(10.0))
    window._calibration_poll()
    assert results == [True]


def test_a_calibration_with_a_step_waits_for_the_stepped_chains_readings(window):
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', 'stepped', ('stream',)
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._calibration_poll()
    assert results == [] and window._calibration is not None       # the step's chain is not measured yet
    quality_tiers.cache().put('stepped', quality_tiers.Costs(9.0), 'stepped', ('stream',))
    window._calibration_poll()
    assert results == [True] and window._calibration is None


def test_a_calibration_with_the_step_up_waits_for_its_readings_too(window):
    """Where the calibration clip's chain took Double Max in Double Movie's place, the clip plays on until that
    chain is in the cache as well (its own entry), so the first film starts with it; also while Double Max's
    shader is still written. Not while something is being prepared (the screen's limit bounds the wait)."""
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    window._tier_up_key, window.doubler_up = 'up', True
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._calibration_poll()
    assert results == [] and window._calibration is not None       # the chain with Double Max is not measured yet
    window.doubler_up, window._max_up_wait = False, True
    window._calibration_poll()
    assert results == []                                             # nor while its shader is written
    quality_tiers.cache().put('up', quality_tiers.Costs(20.0), 'up', quality_tiers.UP_STEPS)
    window._calibration_poll()
    assert results == [True] and window._calibration is None


def test_a_calibration_plays_on_until_the_chains_readings_decided_the_step_up(window, monkeypatch):
    """The chain's own reading is cached after the first reading, the step up is tried only after the second that
    fits: the clip plays on until then, or the first film would switch the doubler. It ends once those readings
    took no step up, and at once where the step up may not be taken."""
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    window._tier_up_key, window.doubler_model, window.doubler_mma = 'up', 'clean', True
    off = ['']
    monkeypatch.setattr(window, '_tier_up_off', lambda: off[0])
    monkeypatch.setattr(window, '_doubler_pending', lambda model: False)
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._tier_fits = 1
    window._calibration_poll()
    assert results == [] and window._calibration is not None       # one reading fits: the step up is not tried yet
    off[0] = 'on the battery'
    assert not window._tier_up_open()                               # it may not be taken: nothing to wait for
    off[0], window.doubler_mma = '', False
    assert not window._tier_up_open()                               # nothing is estimated from plain passes
    window.doubler_mma = True
    assert window._tier_up_open()
    window._tier_fits = window.SLOW_READINGS                        # two fitted, and it was not taken (no room)
    window._calibration_poll()
    assert results == [True] and window._calibration is None


def test_a_calibration_does_not_wait_for_the_step_up_while_something_is_prepared(window, monkeypatch):
    """No reading is taken while something is prepared for this GPU, and how long that takes is not the clip's
    to wait for: the clip ends at the chain's own reading, and the first film's readings try the step up."""
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    window._tier_up_key, window.doubler_model, window._tier_fits = 'up', 'clean', 1
    window.doubler_mma = True
    monkeypatch.setattr(window, '_tier_up_off', lambda: '')
    monkeypatch.setattr(window, '_doubler_pending', lambda model: False)
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    monkeypatch.setattr(window, 'preparing', lambda: ['Deband'])
    assert window._tier_up_open()                   # undecided, and still
    window._calibration_poll()
    assert results == [True] and window._calibration is None


def test_a_calibration_without_the_step_up_ends_at_the_chains_own_reading(window):
    """The control: the same chain with no step up taken ends once its own reading is cached."""
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    window._tier_up_key = 'up'
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._calibration_poll()
    assert results == [True]


def test_a_calibration_says_how_its_time_went(window, monkeypatch):
    """The Playback log's line for a calibration clip says how its time went, longest first: each reason Fit to
    this GPU took no reading (the clip loading, a plugin being prepared, the warm-up rendering, ...) and the time
    it could measure. A first launch on a Windows HDR desktop measured nothing for one clip in 45 s, with no
    record of why."""
    from luxacris import local_app, quality_tiers

    class Clock:                                     # local_app's clock, moved by the test (other calls: time's)
        now = 100.0

        def monotonic(self):
            return self.now

        def __getattr__(self, name):
            return getattr(time, name)
    clock = Clock()
    monkeypatch.setattr(local_app, 'time', clock)
    monkeypatch.setattr(window, '_tier_tracked', lambda: True)     # a chain Fit to this GPU can step: no 8 s end
    notes = []
    window.backend.note = notes.append
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    clock.now += 1.5
    window._calibration_poll()                       # not loaded yet
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    held = ['the warm-up rendering']
    monkeypatch.setattr(window, '_tier_held', lambda: held[0])
    for _ in range(4):
        clock.now += 10.0
        window._calibration_poll()
    assert window._tier_measurable() is False
    held[0] = ''
    clock.now += 2.0
    window._calibration_poll()
    assert results == [] and window._calibration is not None
    # what became of the readings taken meanwhile (_tier_outcome), most first; closing the clip forgets them
    window._tier_outcome('over the frame budget')
    for _ in range(3):
        window._tier_outcome('while a shader held the render')
    clock.now += 0.2                                 # the screen's 45 s limit ends it between two polls
    window.end_calibration(False)
    assert notes[-1] == (f'Player: Fit to this GPU · {prepare_screen.CALIBRATIONS[0].step}: nothing measured '
                         '(the warm-up rendering 40.0 s, measurable 2.2 s, the clip loading 1.5 s; '
                         'readings: 3 while a shader held the render, 1 over the frame budget)')
    assert window._tier_outcomes == {}
    # measured: the same account
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', None, ()
    clock.now += 3.0
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    window._calibration_poll()
    assert results == [False, True] and notes[-1].endswith(': measured (measurable 3.0 s; no readings)')


def test_fit_to_this_gpu_says_why_it_takes_no_reading(window, monkeypatch):
    """_tier_held: why no reading is taken now, in _tier_measurable's order, '' when one is."""
    from luxacris.player_motion import MOTION_WAITING
    window.video_params, window.scale_state = {'w': 1920, 'h': 1080}, object()
    monkeypatch.setattr(window, 'preparing', lambda: [])
    monkeypatch.setattr(window, 'paused', False, raising=False)
    window.doubler_off, window.motion_status = '', ''
    before = window.rca_warmup, window.preparation
    window.rca_warmup = window.preparation = None
    assert window._tier_held() == '' and window._tier_measurable()
    busy = type('Busy', (), {'busy': True})()
    cases = [
        ('preparation', busy, 'the preparation for this GPU'),
        ('rca_warmup', busy, 'the warm-up rendering'),
        ('motion_status', MOTION_WAITING, "Motion's shader being written"),
        ('doubler_off', 'shader being written', "Double Max's shader being written"),
    ]
    window._doubler_wanted = 'max'
    try:
        for name, value, said in cases:                 # each one shown over those after it
            setattr(window, name, value)
            assert window._tier_held() == said and not window._tier_measurable(), name
        # Fit to this GPU's steps: Double Movie's in Double Max's place, Double Stream's (_doubler_wanted: the model
        # written, test_quality_tiers' Max step)
        for wanted, model in (('clean', 'Double Movie'), ('streamed', 'Double Stream')):
            window._doubler_wanted = wanted
            assert window._tier_held() == f"{model}'s shader being written"
    finally:
        window.rca_warmup, window.preparation = before
    monkeypatch.setattr(window, 'preparing', lambda: ['Restore', 'Double'])
    assert window._tier_held() == 'Restore, Double being prepared for this GPU'
    monkeypatch.setattr(window, 'isMinimized', lambda: True)
    assert window._tier_held() == 'the window hidden' and not window._tier_measurable()
    monkeypatch.setattr(window, 'paused', True, raising=False)
    assert window._tier_held() == 'paused'
    window.scale_state = None
    assert window._tier_held() == 'no picture yet'
    window.compare.setChecked(True)
    assert window._tier_held() == 'Compare on'
    window.compare.setChecked(False)


def test_a_calibration_never_waits_for_a_stepped_chain_that_is_being_prepared(window, monkeypatch):
    """Double Stream's step waiting for its programs (the screen prepares only its own models): no reading can
    write the stepped chain's entry, so the clip ends measured with the whole chain's
    (tests/test_quality_tiers.py has the player's state then)."""
    from luxacris import quality_tiers
    window.enable_preparation(screen=True)
    results = []
    window.calibrate(prepare_screen.CALIBRATIONS[0], results.append)
    window._event({'event': 'file-loaded'})
    rates_known(window)
    window._tier_key, window._tier_step_key, window.tier_steps = 'whole', 'stepped', ('stream',)
    quality_tiers.cache().put('whole', quality_tiers.Costs(10.0))
    monkeypatch.setattr(window, 'preparing', lambda: ['Double'])
    window._calibration_poll()
    assert results == [True] and window._calibration is None


def test_missing_calibration_clips_are_said_in_the_log(window, monkeypatch, tmp_path):
    notes = []
    window.backend.note = notes.append
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', (prepare_screen.Calibration(tmp_path / 'gone.mkv', 'x'),))
    assert not window.can_calibrate()
    assert notes == ['Player: Fit to this GPU: the calibration clips are missing (gone.mkv); '
                     'the first videos played are measured instead']


def test_the_calibration_clips_ship_beside_the_code_not_the_brand_drawings():
    """Synthetic clips (scripts/make_calibration.py), bundled by the installer build;
    the HDR10 one at moderate PQ levels (about SDR's reference white)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert prepare_screen.CALIBRATION_DIR == root / 'luxacris' / 'calibration'
    assert all(c.path.is_file() and c.path.stat().st_size < 3_000_000 for c in prepare_screen.CALIBRATIONS)
    script = (root / 'scripts/make_calibration.py').read_text(encoding='utf-8')
    assert 'PQ_WHITE = 0.58' in script and 'testsrc2' in script


@pytest.fixture
def browser(window, tmp_path, monkeypatch):
    """Both real window classes, with the same private cache and fake renderer as window."""
    from luxacris.app import PlayerWindow
    player = PlayerWindow(settings=QSettings(str(tmp_path / 'youtube.ini'), QSettings.Format.IniFormat))
    render_packets(player, window.fake, monkeypatch)
    player.backend.mpv_path = window.backend.mpv_path
    player.enable_rca_warmup(delay_ms=10 ** 6)
    yield player
    player.close()


@pytest.mark.parametrize('first', ['local', 'browser'])
def test_either_player_finishes_the_record_the_other_window_is_waiting_for(window, browser, monkeypatch, first):
    primary, waiting = (window, browser) if first == 'local' else (browser, window)
    original = gpu_prepare.plan
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: original(ctx)[:2])
    monkeypatch.setattr(prepare_screen, 'CALIBRATIONS', ())
    primary.enable_preparation()
    renderer_known(primary)
    waiting.enable_preparation()
    renderer_known(waiting)
    assert waiting.preparation is None and not waiting.video_covered
    settle()
    for lane in list(primary.preparation.running):
        lane.finish()
    settle()
    if primary.preparation.running:
        next(iter(primary.preparation.running)).finish()
        settle()
    assert primary.preparation.state == 'done' and len(Record(primary.rca_warmup.cache).done) == 2
    waiting._prepare_decide()
    assert waiting.preparation is None and not waiting._prepare_timer.isActive()


@pytest.mark.parametrize('new_driver', [False, True])
def test_browser_resumes_a_killed_writer_for_the_same_signature(browser, monkeypatch, new_driver):
    import subprocess
    import sys
    browser.gpu_context = 'd3d11'
    current, why = browser._prepare_fingerprint()
    assert current and not why
    old = dict(current, driver='an earlier driver') if new_driver else current
    original = gpu_prepare.plan
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: original(ctx)[:2])
    jobs = gpu_prepare.named(gpu_prepare.plan(browser._prepare_context(current)), browser.rca_warmup.name)
    key, unfinished = (item.key for item in jobs)
    failure = 'sharpen:example.glsl:sdr'
    # Abrupt process exit, after its first checkpoint and before recording the second item or unlocking.
    code = """import json, os, sys
from luxacris.gpu_prepare import Lock, Record
folder, signature, key, failure = sys.argv[1:]
lock = Lock(folder)
assert lock.acquire()
record = Record(folder)
record.start(json.loads(signature))
record.item(key, failure, 'shader')
os._exit(17)
"""
    result = subprocess.run([sys.executable, '-c', code, str(browser.rca_warmup.cache), json.dumps(old), key,
                             failure], timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 17
    browser.loaded = True
    browser.enable_preparation()
    browser._prepare_decide()
    assert browser._prepared_failed == ({} if new_driver else {failure: 'shader'})
    assert browser.preparation is None
    browser.request_pause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser._prepare_decide()
    assert browser.preparation is None              # a paused video is playback too
    browser._event({'event': 'end-file', 'reason': 'error'})       # mpv drops the file: no video is loaded
    assert browser._prepare_timer.isActive()
    browser._prepare_decide()
    assert not browser.video_covered and browser.preparation.calibrations == []
    assert [item.key for item in browser.preparation.items] == ([key, unfinished] if new_driver else [unfinished])
    assert browser._prepare_record.data['fingerprint'] == current


def test_browser_withdraws_preparation_on_an_open_and_resumes_only_with_no_video_loaded(browser):
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    prep = browser.preparation
    lane, job = next(iter(prep.running.items()))
    browser.url.setText('https://www.youtube.com/watch?v=abcdefghijk')
    browser.open_source()
    assert browser.preparation is None and not prep.running and lane.retired
    other = gpu_prepare.Lock(browser.rca_warmup.cache)
    assert other.acquire()
    other.release()
    browser._event({'event': 'file-loaded'})
    browser._event({'event': 'playback-restart'})
    pause = {'event': 'property-change', 'name': 'pause', 'data': True}
    browser.set_playback_pause(True, for_switch=True)      # the display's hold, then the viewer's pause
    browser.browser_refresh.held = True
    browser._event(pause)
    browser.browser_refresh.held = False
    browser.request_pause()
    browser._event(pause)
    browser._prepare_decide()
    settle()
    assert browser.preparation is None and not prep.running and not browser._prepare_timer.isActive()
    browser._event({'event': 'end-file', 'reason': 'error'})       # mpv drops the file: no video is loaded
    settle()
    if browser.preparation is None:
        browser._prepare_decide()
        settle()
    second = browser.preparation
    assert list(second.running.values()) == [job]
    browser.park()
    assert browser.preparation is None and not second.running
    browser._event(pause)
    settle()
    assert browser.preparation is None and not second.running and not browser._prepare_timer.isActive()


def test_browser_retries_the_matrix_check_interrupted_by_playback(browser, checking):
    from luxacris import matrix_check
    browser.enable_preparation()
    renderer_known(browser, 'winvk')
    first = browser._matrix_runner
    assert first.started and browser.preparation is None
    browser.set_load_pause(True)            # a paused hand-over
    browser.url.setText('https://www.youtube.com/watch?v=abcdefghijk')
    browser.open_source()
    assert first.cancelled
    first.finish(matrix_check.Verdict(matrix_check.UNKNOWN, matrix_check.CANCELLED))
    assert browser._matrix_runner is None and browser.preparation is None
    browser._event({'event': 'file-loaded'})
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser._event({'event': 'playback-restart'})
    browser._prepare_decide()
    assert len(FakeRunner.made) == 1            # a paused video is playback too
    browser._event({'event': 'end-file', 'reason': 'error'})       # mpv drops the file: no video is loaded
    browser._prepare_decide()
    assert len(FakeRunner.made) == 2 and browser._matrix_runner.started
    browser._matrix_runner.finish(matrix_check.Verdict(matrix_check.OK, '', CHECKED))
    assert browser.preparation.state == 'background' and browser._matrix_store().row(checking.gpu)['state'] == 'ok'


def test_an_unwritable_record_lock_still_allows_the_exclusive_gpu_owner_to_prepare(browser, tmp_path):
    folder = browser.rca_warmup.cache
    browser.gpu_context = 'd3d11'
    current, _ = browser._prepare_fingerprint()
    record = Record(folder)
    record.start(current)
    record.item('bad', 'sharpen:example.glsl:sdr', 'shader')
    (folder / gpu_prepare.Lock.NAME).mkdir()     # readable record, unwritable lock file
    notes = []
    browser.backend.note = notes.append
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    assert browser.preparation is not None and browser._playback.rendering is not None
    assert browser._prepared_failed == record.failed and notes[-1].endswith('items in the background')


def test_browser_yields_a_plan_named_while_the_first_video_opens(browser, monkeypatch):
    from luxacris.app import PlayerWindow
    queued = []
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)
    monkeypatch.setattr(browser, '_shader_worker', lambda: types.SimpleNamespace(submit=queued.append))
    browser.enable_preparation()
    renderer_known(browser)
    assert len(queued) == 1
    browser.loading = True
    queued.pop()()
    assert browser.preparation is None and not browser._prepare_timer.isActive()
    other = gpu_prepare.Lock(browser.rca_warmup.cache)
    assert other.acquire()
    other.release()


def test_missing_record_keeps_a_known_failure_only_for_the_current_gpu(browser, monkeypatch):
    from luxacris import quality_tiers
    browser.gpu_context = 'd3d11'
    current, _ = browser._prepare_fingerprint()
    record = Record(browser.rca_warmup.cache)
    record.start(current)
    record.item('bad', 'sharpen:example.glsl:sdr', 'shader')
    browser.loaded = True
    browser.enable_preparation()
    browser._prepare_decide()
    assert browser._prepared_failed == record.failed
    record.path.unlink()       # a later read gives no verdict
    browser._prepare_decide()
    assert browser._prepared_failed == record.failed
    monkeypatch.setattr(quality_tiers, 'rendering_adapter', lambda *_: (*ADAPTER[:3], 'new driver'))
    browser._prepare_decide()
    assert browser._prepared_failed == {}


@pytest.mark.parametrize('watching_local', [True, False])
@pytest.mark.parametrize('paused_peer', [False, True])
def test_video_in_either_player_excludes_the_other_players_work(window, browser, checking, tmp_path,
                                                                 watching_local, paused_peer):
    """A video loaded in either player, playing or paused, holds off the other player's work and its own."""
    from test_local_player import load
    from luxacris import matrix_check
    watching, waiting = (window, browser) if watching_local else (browser, window)
    clip = tmp_path / 'video.mkv'
    clip.touch()
    def watch():
        if watching_local:
            load(watching, watching.fake, clip)
        else:
            watching.url.setText('https://www.youtube.com/watch?v=abcdefghijk')
            watching.open_source()
            watching._event({'event': 'file-loaded'})
        watching._event({"event": "playback-restart"})
    def gone():
        if watching_local:
            watching.close_file()
        else:
            watching._event({'event': 'end-file', 'reason': 'error'})       # mpv drops the file
    watch()
    assert watching.loaded and not watching.paused
    if paused_peer:
        waiting.loaded = True
        waiting.set_load_pause(True)
    waiting.enable_preparation()
    renderer_known(waiting, 'winvk')
    settle()
    assert waiting.preparation is None and not FakeRunner.made
    watching.request_pause()
    watching._event({'event': 'property-change', 'name': 'pause', 'data': True})
    waiting._prepare_decide()
    assert not FakeRunner.made
    gone()
    waiting._prepare_decide()
    if paused_peer:
        assert not waiting._can_prepare_here() and not FakeRunner.made
        return
    runner, = FakeRunner.made
    assert runner.started
    watch()
    assert runner.cancelled and waiting._matrix_runner is None
    runner.finish(matrix_check.Verdict(matrix_check.DIFFERS, 'interrupted', {}, 'restore'))
    assert waiting._matrix_store().row(checking.gpu) is None
    gone()
    waiting._prepare_decide()
    assert len(FakeRunner.made) == 2 and waiting._matrix_runner.started


@pytest.mark.parametrize('finished', [False, True])
def test_browser_checkpoints_leave_the_first_local_calibration_owed(window, browser, monkeypatch, finished):
    original = gpu_prepare.plan
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: original(ctx)[:1])
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    window.enable_preparation()
    renderer_known(window)
    assert window.preparation is None
    lane, job = next(iter(browser.preparation.running.items()))
    if finished:
        lane.finish()
        settle()
    browser.close()
    record = Record(window.rca_warmup.cache)
    assert record.done == ({job.key} if finished else set()) and not record.data.get('state')
    renderer_known(window)
    assert window.video_covered
    if finished:
        assert window.preparation.items == [] and window.calibrating()
        assert window.preparation.calibrating == prepare_screen.CALIBRATIONS[0]
    else:
        assert window.preparation.calibrations == list(prepare_screen.CALIBRATIONS)


@pytest.mark.parametrize('disposition', [gpu_prepare.DONE, gpu_prepare.BACKGROUND])
@pytest.mark.parametrize('cache_change', ['full', 'render count'])
def test_local_screen_stays_settled_when_fit_replaces_a_reading(window, monkeypatch, disposition, cache_change):
    from luxacris import quality_tiers
    window.gpu_context = 'd3d11'
    fingerprint, _ = window._prepare_fingerprint()
    record = Record(window.rca_warmup.cache)
    record.start(fingerprint)
    record.finish(disposition)
    cache = quality_tiers.cache()
    cache.put('film', quality_tiers.Costs(4.0, renders=2.0))
    if cache_change == 'full':
        monkeypatch.setattr(quality_tiers, 'MAX_ENTRIES', 1)
        time.sleep(.002)
        cache.put('another film', quality_tiers.Costs(5.0))
        assert cache.get('film') is None
    else:
        cache.put('film', quality_tiers.Costs(7.0, renders=1.0))
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: [])
    window.enable_preparation()
    renderer_known(window)
    assert not window.video_covered and not window.calibrating() and window.preparation is None
    assert Record(window.rca_warmup.cache).data['state'] == disposition
    if cache_change == 'render count':
        assert cache.get('film').frame == 7.0


@pytest.mark.parametrize('action', ['keyboard', 'return', 'load'])
def test_browser_stops_the_worker_before_sending_play_or_returning(browser, monkeypatch, action):
    """The worker runs with no video loaded, and an open or the return to the page stops it before its command;
    a paused video has none, so Play is sent at once."""
    if action == 'keyboard':
        browser.loaded = True
        browser.set_load_pause(True)
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    lane = next(iter(browser.preparation.running), None) if browser.preparation else None
    assert (lane is None) == (action == 'keyboard')
    observed = []
    def sent(*args):
        if args[:2] == ('cycle', 'pause') or args[0] == 'loadfile':
            observed.append(lane is None or lane.retired)
    monkeypatch.setattr(browser.backend, 'command', sent)
    if action == 'keyboard':
        browser.toggle_pause()
    elif action == 'load':
        browser.url.setText('https://www.youtube.com/watch?v=abcdefghijk')
        browser.open_source()
    else:
        browser.park()
        observed.append(lane.retired)
    assert observed == [True] and browser.preparation is None
    assert gpu_prepare.Playback(browser.rca_warmup.cache).idle() == (action == 'return')


@pytest.mark.parametrize('state', ['opener', 'bridge', 'restart', 'ended', 'unrequested pause'])
def test_a_busy_player_never_dispatches_a_preparation(browser, monkeypatch, state):
    browser.enable_preparation()
    if state == 'opener':
        monkeypatch.setattr(browser._opener, 'pending', ('video', None, None, 'video', None))
    elif state == 'bridge':
        browser.browser_bridge = types.SimpleNamespace(pending_open={'position': 0})
    elif state == 'restart':
        browser.restart_pending = True
    else:
        browser.loaded = True
        browser.set_load_pause(state == 'ended')
        if state == 'ended':
            browser._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    renderer_known(browser)
    assert not browser.preparation_may_run() and browser.preparation is None
    if state == 'bridge':
        del browser.browser_bridge


@pytest.mark.parametrize('moment', ['pause', 'buffering', 'paused seek', 'paused quality change',
                                    'paused hand-over', 'end'])
def test_a_loaded_video_holds_the_gpu_at_every_moment_it_does_not_play(browser, checking, moment):
    """The matrix cores' check, the preparation and a peer's renderer wait while a video is loaded, whatever
    it shows, and start once mpv drops it."""
    from luxacris.browser_bridge import BrowserBridge
    pause = {'event': 'property-change', 'name': 'pause', 'data': True}
    bridge = browser.browser_bridge = BrowserBridge(browser, name=f'luxacris-moment-{id(browser)}')
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/abcdefghijk', 'paused': moment == 'paused hand-over',
                   'mode': 'attached'})
    browser._event({'event': 'file-loaded'})
    browser._event({'event': 'playback-restart'})
    if moment.startswith('paused') or moment == 'pause':
        browser.request_pause()
        browser._event(pause)
    if moment == 'buffering':
        browser._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': True})
    elif moment == 'paused seek':
        browser.seek_to(12.0)
        browser._event({'event': 'playback-restart'})
    elif moment == 'paused quality change':
        browser._quality_changed()
        browser._event({'event': 'file-loaded'})
        browser._event(pause)
        browser._event({'event': 'playback-restart'})
    elif moment == 'end':
        browser._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        browser._event(pause)
    browser.enable_preparation()
    renderer_known(browser, 'winvk')
    settle()
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert browser.loaded and not FakeRunner.made and browser.preparation is None and not peer.start_renderer()
    browser._event({'event': 'end-file', 'reason': 'error'})       # mpv drops the file: no video is loaded
    browser._prepare_decide()
    runner, = FakeRunner.made
    assert runner.started


@pytest.mark.parametrize('moment', ['pause', 'paused open'])
def test_an_option_turned_on_in_a_pause_compiles_in_the_pause(browser, moment):
    """The video's own warm-ups (the programs of an option the viewer turns on, not yet compiled for this GPU) are
    admitted while its video is loaded, paused or not (the viewer's pause; a video opened paused, also before mpv says
    so), beside it: they hold no announcement, so its Play waits for none of them. The background preparation still
    waits for no video loaded."""
    from luxacris.browser_bridge import BrowserBridge
    bridge = browser.browser_bridge = BrowserBridge(browser, name=f'luxacris-option-{id(browser)}')
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/abcdefghijk', 'paused': moment == 'paused open',
                   'mode': 'attached'})
    browser._event({'event': 'file-loaded'})       # a paused open: before mpv's pause notification
    if moment == 'pause':
        browser._event({'event': 'playback-restart'})
        browser.request_pause()
        browser._event({'event': 'property-change', 'name': 'pause', 'data': True})

    class Worker(QObject):
        released = Signal()
    assert browser._admit_warmup(Worker())
    assert not browser._running_renderers and not browser.preparation_may_run()


def test_a_lock_wait_does_not_spend_the_next_renderer_deadline(window):
    other = gpu_prepare.Lock(window.rca_warmup.cache)
    assert other.acquire()
    window.enable_preparation()
    renderer_known(window)
    assert window._prepare_waiting_peer
    window._prepare_since -= window.PREPARE_WAIT_S + 1
    window._renderer_awaited = True
    window._prepare_decide()
    assert window._prepare_timer.isActive() and window._prepare_waiting_peer
    other.release()
    window._prepare_decide()
    assert window._prepare_timer.isActive() and not window._prepare_waiting_peer
    window._renderer_awaited = False
    window._prepare_decide()
    assert window.video_covered


def test_waiting_for_a_warmup_owner_reports_one_wait(window, monkeypatch):
    peer = gpu_prepare.Playback(window.rca_warmup.cache)
    assert peer.start_renderer()
    notes = []
    monkeypatch.setattr(window.backend, 'note', notes.append)
    try:
        window.enable_preparation()
        renderer_known(window)
        window._prepare_decide()
        assert sum('waiting for another player window' in line for line in notes) == 1
    finally:
        peer.end()
    window._prepare_decide()
    assert window.video_covered


def test_a_failed_plan_changes_no_local_screen_disposition(window, monkeypatch):
    def failed(context):
        raise ValueError('cannot name the picture options')
    monkeypatch.setattr(gpu_prepare, 'plan', failed)
    window.enable_preparation()
    renderer_known(window)
    assert not window.video_covered and window.preparation is None
    assert not Record(window.rca_warmup.cache).data.get('state')
    other = gpu_prepare.Lock(window.rca_warmup.cache)
    assert other.acquire()
    other.release()


def test_closing_the_browser_with_live_workers_releases_both_locks(browser):
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    record = gpu_prepare.Lock(browser.rca_warmup.cache)
    activity = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert not record.acquire() and not activity.start_renderer()
    browser.close()
    assert record.acquire() and activity.start_renderer()
    record.release()
    activity.end()


def test_two_watching_windows_hold_playback_until_the_last_one_pauses(tmp_path):
    a, b, owner = (gpu_prepare.Playback(tmp_path) for _ in range(3))
    assert a.announce() and b.announce()
    a.paused()
    assert not owner.start_renderer()
    b.paused()
    assert owner.start_renderer()
    owner.end()


def test_the_local_screen_still_works_with_a_read_only_checkpoint_lock(window):
    import stat
    lock = window.rca_warmup.cache / gpu_prepare.Lock.NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.touch()
    lock.chmod(stat.S_IREAD)
    try:
        window.enable_preparation()
        renderer_known(window)
        assert window.video_covered and window.preparation.calibrations == list(prepare_screen.CALIBRATIONS)
        assert window._playback.rendering is not None
    finally:
        lock.chmod(stat.S_IWRITE | stat.S_IREAD)


def test_peer_intent_stops_a_live_worker_before_either_lock_is_released(browser, monkeypatch):
    browser.enable_preparation()
    renderer_known(browser)
    settle()
    warm = browser.rca_warmup
    lock = gpu_prepare.Lock(warm.cache)
    observed = []

    class Child(QObject):
        released = Signal()
    child = Child()
    child.process = types.SimpleNamespace(kill=lambda: observed.append(
        (lock.acquire(), browser._playback.rendering is not None)))
    assert browser._admit_warmup(child)
    warm.retiring[child] = (None, None)
    peer = gpu_prepare.Playback(warm.cache)
    assert peer.announce()
    try:
        browser._work_watch.timeout.emit()
        assert observed == [(False, True)] and browser.preparation is None
        assert not lock.acquire() and peer.renderer_busy()
        warm.retiring.pop(child)
        child.released.emit()
        assert not peer.renderer_busy() and lock.acquire()
    finally:
        warm.retiring.pop(child, None)
        peer.paused()
        lock.release()


def test_a_calibration_interrupted_by_the_other_player_is_still_owed(window, browser, monkeypatch):
    monkeypatch.setattr(gpu_prepare, 'plan', lambda ctx: [])
    window.enable_preparation()
    renderer_known(window)
    assert window.calibrating() and window.video_covered
    browser.loaded = True
    browser.set_load_pause(True)
    browser.unpause()
    assert not window.calibrating() and not window.video_covered
    record = Record(window.rca_warmup.cache)
    assert not record.data.get('state') and not record.data.get('calibrations')
    browser._event({'event': 'property-change', 'name': 'pause', 'data': False})
    browser.request_pause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    window._prepare_decide()
    assert not window.calibrating()             # the other player's paused video is playback too
    browser.park()                              # back to the page
    window._prepare_decide()
    assert window.calibrating() and window.preparation.calibrating == prepare_screen.CALIBRATIONS[0]


def test_a_resume_waits_for_an_independent_gpu_owner_without_holding_qt(browser, window):
    from PySide6.QtCore import QTimer
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    browser.loaded = True
    browser.set_load_pause(True)
    try:
        browser.unpause()
        assert ('set_property', 'pause', False) not in window.fake.calls
        browser._playback.deadline = float('inf')    # this test covers acknowledgement before expiry
        awake = []
        QTimer.singleShot(0, lambda: awake.append(True))
        settle()
        assert awake and browser._playback.wait.isActive()
    finally:
        peer.end()
    browser._playback.grant()
    assert window.fake.calls.count(('set_property', 'pause', False)) == 1


def test_playback_drains_workers_already_retiring_from_the_local_screen(window, browser):
    window.enable_preparation()
    renderer_known(window)
    settle()
    preparation = window.preparation
    assert len(preparation.lanes) > 1
    lanes = list(preparation.lanes)
    window.skip_preparation()
    assert any(lane.retired for lane in lanes)
    browser.loaded = True
    browser.set_load_pause(True)
    browser.unpause()
    assert all(lane.retired for lane in lanes)


def test_idle_shader_warmups_obey_playback_and_keep_the_selected_job(window, browser, monkeypatch):
    warm = browser.rca_warmup
    job = item('test').job
    warm.queue = [job]
    window.loaded = True
    window.unpause()
    assert not warm.admit()
    window.request_pause()
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert not warm.admit()                     # the other player's paused video is playback too
    window.close_file()
    worker = FakeLane()
    assert warm.admit(worker)
    warm.queue = []
    warm.current = job
    warm.urgent['restore'] = job
    window.loaded = True
    window.unpause()
    assert warm.current is None and warm.queue == [job] and warm.urgent == {'restore': job}
    assert not warm.admit()
    # This window now needs the option for its own playing video.
    browser.loaded = True
    browser.unpause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': False})
    assert warm.admit()


def test_a_busy_gpu_keeps_a_queued_warmup_from_launching(tmp_path, monkeypatch):
    warm = shader_warmup.RcaWarmup(cache=tmp_path)
    job = item('test').job
    warm.queue = [job]
    warm.admit = lambda: False
    checked = []
    monkeypatch.setattr(warm, '_unknown', lambda candidate: checked.append(candidate) or False)
    monkeypatch.setattr(warm, 'ready', lambda candidate: True)
    warm._next()
    assert checked == [] and warm.queue == [job] and warm.playback_retry.isActive()
    warm.admit = lambda: True
    warm.playback_retry.timeout.emit()
    assert checked == [job] and warm.queue == []
    warm.stop()


@pytest.mark.parametrize('source', ['bridge', 'file'])
def test_an_open_waiting_for_its_renderer_or_file_header_stops_a_peer(window, browser, monkeypatch, source):
    window.enable_preparation()
    renderer_known(window)
    settle()
    lane = next(iter(window.preparation.running))
    if source == 'bridge':
        from luxacris.browser_bridge import BrowserBridge
        browser.restart_pending = True
        bridge = browser.browser_bridge = BrowserBridge(browser, name=f'luxacris-open-{id(browser)}')
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/abcdefghijk', 'mode': 'attached'})
        assert bridge.pending_open
    else:
        def pending(name, work, deliver, **kwargs):
            browser._opener.pending = (name, deliver, None, kwargs['path'], kwargs['failed'])
        monkeypatch.setattr(browser._opener, 'start', pending)
        browser.url.setText('clip.mkv')
        browser.open_source()
        assert browser._opener.pending and browser._opener.opening() is None
    assert lane.retired and window.preparation is None
    assert not gpu_prepare.Playback(browser.rca_warmup.cache).start_renderer()


def test_calibration_stop_waits_for_its_own_idle_notification(browser, monkeypatch):
    from PySide6.QtNetwork import QLocalSocket
    backend = browser.backend
    observer = len(backend.observed) + 1
    monkeypatch.setattr(backend.socket, 'state', lambda: QLocalSocket.LocalSocketState.ConnectedState)
    received = []
    backend.when_idle(lambda: received.append('idle'))
    for identity, idle in ((observer, False), (observer + 1, True), (observer, True)):
        assert received == []
        backend.lines.append(json.dumps({'event': 'property-change', 'id': identity,
                                         'name': 'idle-active', 'data': idle}).encode())
        backend._dispatch()
    assert received == ['idle']


def test_closing_a_local_file_keeps_its_announcement_until_mpv_is_idle(window, browser, monkeypatch):
    window.loaded = True
    window.unpause()
    idle = []
    monkeypatch.setattr(window.backend, 'when_idle', idle.append)
    window.close_file()
    browser.enable_preparation()
    renderer_known(browser)
    assert len(idle) == 1 and browser.preparation is None
    idle.pop()()
    browser._prepare_decide()
    assert browser.preparation is not None


def test_a_paused_seek_waits_for_the_peer_and_keeps_the_video_announced_after_its_frame(window, browser):
    browser.loaded = True
    browser.set_load_pause(True)
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    try:
        browser.seek_to(12.0)
        assert browser._playback.wait.isActive()
        assert not any(c[0] == 'seek' for c in window.fake.calls)
    finally:
        peer.end()
    browser._playback.grant()
    assert any(c[0] == 'seek' for c in window.fake.calls) and not peer.start_renderer()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser._event({'request_id': browser._moves[0].request, 'error': 'success'})
    browser._event({'event': 'seek'})
    assert not peer.start_renderer()
    browser._event({'event': 'playback-restart'})
    assert not peer.start_renderer() and browser._playback.phase == 'playing'   # a paused video is playback too


def test_neither_a_display_hold_nor_the_viewers_pause_ends_the_announcement(browser):
    browser.loaded = True
    browser.unpause()
    browser.set_playback_pause(True, for_switch=True)
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert browser._playback.playing is not None
    browser.request_pause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert browser._playback.playing is not None


@pytest.mark.parametrize('action', ['play', 'open'])
def test_a_stalled_renderer_in_another_process_releases_playback_at_the_limit(window, browser, monkeypatch, action):
    import subprocess
    import sys
    session = browser._playback
    code = ("from luxacris.gpu_prepare import Playback; import sys; "
            "peer=Playback(sys.argv[1]); assert peer.start_renderer(); print('held', flush=True); input()")
    with subprocess.Popen([sys.executable, '-u', '-c', code, str(session.folder)],
                          creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as peer:
        try:
            assert peer.stdout.readline().strip() == 'held'
            notes = []
            monkeypatch.setattr(browser.backend, 'note', notes.append)
            cmd = ('loadfile', 'film') if action == 'open' else ('set_property', 'pause', False)
            from test_prepare_mpv import wait
            started = time.monotonic()
            browser.backend.command(*cmd)
            assert session.wait.isActive() and cmd not in window.fake.calls
            assert wait(qapp(), lambda: cmd in window.fake.calls, 5)
            # reckoned as the session reckons its deadline: the clock's 15.6 ms ticks can give the deadline itself,
            # where `now - started` falls a rounding under the limit
            assert time.monotonic() >= started + session.RENDERER_STOP_MS / 1000
            assert window.fake.calls.count(cmd) == 1 and not session.wait.isActive()
            assert notes == ['Player: GPU preparation did not stop in time. Playback is starting.']
        finally:
            peer.communicate('exit\n', timeout=10)


def test_a_completed_ordinary_warmup_releases_its_reservation(window, browser):
    worker = FakeLane()
    assert window._admit_warmup(worker)
    assert not browser._playback.start_renderer()
    worker.released.emit()
    assert browser._playback.start_renderer()
    browser._playback.end()


def test_a_first_local_launch_with_a_file_records_background_before_it_closes(window, browser):
    window.loaded = True
    window.local_path = 'film.mkv'
    window.unpause()
    window.enable_preparation(screen=False)
    renderer_known(window)
    assert window.preparation is None
    cache = window.rca_warmup.cache
    assert Record(cache).data['state'] == gpu_prepare.BACKGROUND
    window.close()
    # The next home launch reads this exact disposition in _prepare_start.
    from luxacris.local_app import LocalPlayerWindow
    home = LocalPlayerWindow(settings=window.settings, library=window.library)
    try:
        home.backend.mpv_path = window.backend.mpv_path
        home.enable_rca_warmup(delay_ms=10 ** 6)
        home.enable_preparation()
        renderer_known(home)
        assert not home.video_covered and not home.calibrating()
    finally:
        home.close()


def test_a_close_then_open_during_a_handoff_still_waits_for_the_renderer(browser, window, monkeypatch):
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    idle = []
    monkeypatch.setattr(browser.backend, 'when_idle', idle.append)
    try:
        browser.backend.command('loadfile', 'first')
        browser.backend.set('volume', 47)
        with browser.backend.picture():         # a picture change: one set-options, kept as a setting is
            browser.backend.set('deband', True)
            browser.backend.set('dither-depth', 10)
        loads = [cmd[0] for cmd in window.fake.calls].count('set-options')
        browser.backend.command('stop')
        assert [cmd[0] for cmd in window.fake.calls].count('set-options') == loads + 1
        browser.backend.command('loadfile', 'second')
        idle.pop()()
        assert not any(command[0] == 'loadfile' for command in window.fake.calls)
    finally:
        peer.end()
    browser._playback.grant()
    assert [cmd for cmd in window.fake.calls if cmd[0] == 'loadfile'] == [('loadfile', 'second')]
    assert ('set_property', 'volume', 47) in window.fake.calls


@pytest.mark.parametrize('trigger', ['seek', 'loadfile'])
@pytest.mark.parametrize('end', [None, 'eof', 'error', 'stop', 'quit'])
def test_settings_held_for_a_preparation_survive_every_cancel_but_quit(browser, window, monkeypatch, trigger, end):
    """While a preparation holds the renderer the viewer's commands wait, a picture change's and a property's too.
    Those settings are the picture's state, not the file's: they reach mpv when the file ends meanwhile (eof, error,
    stop) as when it does not, and only quit drops them; pause is the file's, dropped with it; nothing waits behind
    them, the next change goes at once."""
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    idle = []
    monkeypatch.setattr(browser.backend, 'when_idle', idle.append)
    browser.loaded = True
    try:
        browser.backend.command(*(('seek', 600, 'absolute') if trigger == 'seek' else ('loadfile', 'first')))
        assert browser._playback.wait.isActive()
        start = len(window.fake.calls)
        with browser.backend.picture():
            browser.backend.set('deband', True)
            browser.backend.set('dither-depth', 10)
        browser.backend.set('volume', 47)
        browser.backend.set('pause', True)
        assert window.fake.calls[start:] == []      # held
        if end in ('stop', 'quit'):
            browser.backend.command(end)
        elif end:
            browser._event({'event': 'end-file', 'reason': end})
    finally:
        peer.end()
    browser._playback.grant()
    while idle:
        idle.pop()()
    held = [('set-options', {'deband': True, 'dither-depth': 10}), ('set_property', 'volume', 47)]
    assert [call for call in window.fake.calls[start:] if call in held] == ([] if end == 'quit' else held)
    assert (('set_property', 'pause', True) in window.fake.calls[start:]) == (end is None)
    before = len(window.fake.calls)
    with browser.backend.picture():
        browser.backend.set('deband', False)
        browser.backend.set('dither-depth', 8)
    assert window.fake.calls[before:] == [('set-options', {'deband': False, 'dither-depth': 8})]


def test_a_paused_native_release_leaves_no_playback_announcement(window, browser):
    from luxacris.browser_bridge import BrowserBridge
    bridge = browser.browser_bridge = BrowserBridge(browser, name=f'luxacris-release-{id(browser)}')
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/abcdefghijk', 'paused': True, 'mode': 'attached'})
    browser._event({'event': 'file-loaded'})
    browser._event({'event': 'playback-restart'})
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    reply = bridge.handle({'action': 'release', 'video': 'abcdefghijk'})
    assert reply['paused'] and browser._parked and window._playback.start_renderer()
    window._playback.end()


def test_selecting_a_playlist_entry_waits_for_the_peer_renderer(window, browser):
    peer = browser._playback
    assert peer.start_renderer()
    try:
        window.backend.command('playlist-play-index', 2)
        assert ('playlist-play-index', 2) not in window.fake.calls
    finally:
        peer.end()
    window._playback.grant()
    assert ('playlist-play-index', 2) in window.fake.calls


def test_a_new_work_owner_yields_the_reservation_to_announced_playback(tmp_path):
    owner, viewer = gpu_prepare.Playback(tmp_path), gpu_prepare.Playback(tmp_path)
    assert viewer.announce()
    assert not owner.start_renderer() and owner.rendering is None and not viewer.renderer_busy()
    viewer.paused()


def test_calibration_stores_its_measurement_at_the_current_render_count(window, monkeypatch):
    from luxacris import quality_tiers
    window.calibrate(prepare_screen.CALIBRATIONS[0], lambda ok: None)
    window._event({'event': 'file-loaded'})
    window._tier_key = 'film'
    monkeypatch.setattr(window, '_tier_renders', lambda: 2.5)
    monkeypatch.setattr(window, '_tier_up_open', lambda: False)
    monkeypatch.setattr(window, '_tier_tracked', lambda: True)
    quality_tiers.cache().put('film', quality_tiers.Costs(8.0, renders=1.0))
    window._tier_store(quality_tiers.Costs(4.0, renders=2.5))
    window._calibration_poll()
    assert quality_tiers.cache().get('film', renders=2.5).frame == 4.0 and not window.calibrating()


@pytest.mark.parametrize('which', ['intent', 'render'])
def test_an_unopenable_activity_file_never_holds_a_video(browser, window, which):
    session = browser._playback
    path = getattr(session, which)
    path.mkdir(parents=True)  # opening a directory as the lock file fails
    browser.backend.command('loadfile', 'film')
    assert ('loadfile', 'film') in window.fake.calls and not session.wait.isActive()


def test_the_planners_record_lock_does_not_hold_play(browser, window):
    lock = gpu_prepare.Lock(browser.rca_warmup.cache)
    assert lock.acquire()
    try:
        browser.loaded = True
        browser.unpause()
        assert ('set_property', 'pause', False) in window.fake.calls
    finally:
        lock.release()


def paused_at(browser, seconds):
    browser.loaded, browser.duration = True, 600.0
    browser.set_load_pause(True)
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser._event({'event': 'property-change', 'name': 'time-pos', 'data': seconds})


@pytest.mark.parametrize('second', ['seek', 'back step'])
def test_playback_keeps_the_renderer_through_the_viewers_moves_and_after(browser, window, second):
    """Paused, a seek and then another seek or a back step: mpv runs them one after the other (their owner,
    PlayerWindow.seek_toward), the session seeks until the last has ended, refused or not, and the paused video keeps
    the renderer then too; a late answer of the first is no answer of the second."""
    paused_at(browser, 0.0)
    browser.seek_to(1.0)
    first = browser._moves[0].request
    browser.seek_to(2.0) if second == 'seek' else browser.frame_step(False)
    cmd = ('seek', 2.0, 'absolute+exact') if second == 'seek' else ('frame-back-step',)
    assert cmd not in window.fake.calls
    browser._event({'request_id': first, 'error': 'success'})
    browser._event({'event': 'seek'})
    browser._event({'event': 'playback-restart'})
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert cmd in window.fake.calls and not peer.start_renderer()
    browser._event({'request_id': first, 'error': 'invalid parameter'})
    assert not peer.start_renderer() and browser._playback.phase == 'seeking'
    browser._event({'request_id': browser._moves[0].request, 'error': 'invalid parameter'})
    assert not browser.seek_pending() and browser._playback.phase == 'playing'
    assert not peer.start_renderer()        # a paused video is playback too


def test_a_forward_frame_step_ends_at_mpvs_answer_and_the_seek_after_it_follows(browser, window):
    """mpv's forward frame step plays one frame and pauses again, with no playback-restart, and promises neither (at
    the end it changes nothing): the step ends at mpv's answer only, and a seek asked after it goes then; the paused
    video keeps the renderer throughout."""
    paused_at(browser, 10.0)
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    browser.frame_step(True)
    step = browser._moves[0].request
    browser.seek_to(2.0)
    assert ('frame-step',) in window.fake.calls and ('seek', 2.0, 'absolute+exact') not in window.fake.calls
    assert not peer.start_renderer()
    browser._event({'request_id': step, 'error': 'success'})
    assert ('seek', 2.0, 'absolute+exact') in window.fake.calls and browser._playback.phase == 'seeking'
    browser._event({'request_id': browser._moves[0].request, 'error': 'success'})
    browser._event({'event': 'seek'})
    browser._event({'event': 'playback-restart'})
    assert not browser.seek_pending() and browser._playback.phase == 'playing'
    browser.frame_step(True)
    browser._event({'request_id': browser._moves[0].request, 'error': 'success'})    # and nothing more
    assert not browser.seek_pending() and browser._playback.phase == 'playing'
    assert not peer.start_renderer()        # a paused video is playback too


def test_a_park_ends_the_viewers_seek_held_for_the_renderer(browser, window):
    """The browser takes its video back while a seek waits for the renderer: the seek is dropped with the session's
    commands, and nothing of it is sent later; the clock is the picture's."""
    paused_at(browser, 100.0)
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    try:
        window.fake.clear()
        browser.seek_to(500.0)
        assert browser.shown_position() == 500.0 and browser._playback.commands and not window.fake.named('seek')
        browser.park()
        assert not browser._playback.commands and not window.fake.named('seek')
        assert not browser.seek_pending() and browser.shown_position() == browser.position == 100.0
    finally:
        peer.end()
    browser._playback.grant()
    assert not window.fake.named('seek')


def test_replacing_a_load_waits_for_the_new_files_frame(browser):
    browser.set_load_pause(True)
    browser.backend.command('loadfile', 'old')
    browser._event({'event': 'file-loaded'})
    browser.backend.command('loadfile', 'new')
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser._event({'event': 'playback-restart'})
    assert browser._playback.phase == 'opening' and browser._playback.frame_request is not None
    browser._event({'event': 'file-loaded'})
    browser._event({'event': 'playback-restart'})
    assert browser._playback.phase == 'playing' and browser._playback.frame_request is None
    assert browser._playback.playing is not None        # paused at its first frame: playback too


@pytest.mark.parametrize('state', ['playing', 'waiting', 'display hold'])
def test_a_moving_release_ends_native_intent_and_park_starts_no_gpu_jobs(window, browser, state):
    from luxacris.browser_bridge import BrowserBridge
    bridge = browser.browser_bridge = BrowserBridge(browser, name=f'luxacris-park-{id(browser)}')
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    if state == 'waiting':      # before the open, which waits for it (a paused video holds a renderer off)
        assert peer.start_renderer()
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/abcdefghijk', 'paused': state != 'waiting',
                   'mode': 'attached'})
    if state != 'waiting':
        browser._event({'event': 'file-loaded'})
        browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
        browser._event({'event': 'playback-restart'})
    try:
        bridge.handle({'action': 'pause', 'value': False, 'video': 'abcdefghijk'})
        if state == 'display hold':
            browser._event({'event': 'property-change', 'name': 'pause', 'data': False})
            browser.set_playback_pause(True, for_switch=True)
            browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
        if state == 'waiting':
            assert browser._playback.wait.isActive() and not browser._admit_warmup()
        assert browser._playback.playing is not None
        reply = bridge.handle({'action': 'release', 'video': 'abcdefghijk'})
        assert not reply['paused'] and browser._parked and peer.idle()
        assert not browser._playback.wait.isActive() and not browser._admit_warmup()
        browser.enable_preparation()
        renderer_known(browser)
        assert browser.preparation is None and browser._matrix_runner is None
    finally:
        peer.end()


def test_a_preparation_building_its_first_clip_cannot_delay_play(window, browser, monkeypatch):
    monkeypatch.setattr(FakeLane, 'request', lambda lane, prewarm: lane.requests.append(prewarm))
    window.enable_preparation()
    renderer_known(window)
    assert window.preparation.running and not browser._playback.renderer_busy()
    browser.loaded = True
    browser.unpause()
    assert ('set_property', 'pause', False) in window.fake.calls and not browser._playback.wait.isActive()


def test_a_waiting_video_cannot_launch_its_selected_warmup(browser):
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert peer.start_renderer()
    try:
        browser.loaded = True
        browser.paused = False
        browser.unpause()
        assert browser._warm_for_video() and browser._playback.wait.isActive()
        assert not browser._admit_warmup()
    finally:
        peer.end()


def test_a_second_pause_leaves_no_room_for_a_renderer_and_play_goes_at_once(browser, window):
    browser.loaded = True
    browser.set_load_pause(True)
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    browser.unpause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': False})
    browser.request_pause()
    browser._event({'event': 'property-change', 'name': 'pause', 'data': True})
    peer = gpu_prepare.Playback(browser.rca_warmup.cache)
    assert browser._playback.playing is not None and not peer.start_renderer()
    sent = window.fake.calls.count(('set_property', 'pause', False))
    browser.unpause()
    assert window.fake.calls.count(('set_property', 'pause', False)) == sent + 1
    assert not browser._playback.wait.isActive()


def test_an_error_end_keeps_intent_until_mpv_confirms_idle(browser, monkeypatch):
    browser.loaded = True
    browser.unpause()
    idle = []
    monkeypatch.setattr(browser.backend, 'when_idle', idle.append)
    browser._event({'event': 'end-file', 'reason': 'error'})
    assert browser._playback.playing is not None and idle
    idle[0]()
    assert browser._playback.playing is None


@pytest.mark.parametrize('restart', [False, True])
def test_renderer_exit_finishes_its_idle_callbacks_and_native_announcement(browser, monkeypatch, restart):
    from PySide6.QtCore import QProcess
    browser.loaded = True
    browser.unpause()
    backend = browser.backend
    callbacks = []
    backend.idle_callbacks.append(lambda: callbacks.append(True))
    backend.closing = True
    backend._restarting = restart
    backend._restart_start = ('next',)
    monkeypatch.setattr(backend, '_start_new', lambda: None)
    backend._finished(0, QProcess.ExitStatus.NormalExit)
    assert callbacks == [True] and not backend.idle_callbacks
    assert browser._playback.playing is None


def test_interrupt_kills_a_compiler_that_was_already_retiring(window):
    window.enable_preparation()
    renderer_known(window)
    settle()
    prep = window.preparation
    window.skip_preparation()
    lane = next(iter(prep.retiring))
    killed = []
    class Child(QObject):
        released = Signal()
    child = Child()
    child.process = types.SimpleNamespace(kill=lambda: killed.append(child))
    assert window._admit_warmup(child)
    lane.retiring[child] = (None, None)
    try:
        window._interrupt_preparation()
        assert killed == [child] and child in window._draining
        assert window._playback.renderer_busy()
    finally:
        lane.retiring.clear()
        child.released.emit()
    assert not window._playback.renderer_busy()


def test_closing_the_owner_keeps_its_child_registered_until_exit(window, browser):
    from luxacris.backend import MpvBackend
    assert window._begin_gpu_work()
    child = MpvBackend(window)
    window._watch_children([child])
    try:
        assert not window.close()
        assert browser._playback.renderer_busy()
    finally:
        child.released.emit()
        settle()
    assert not browser._playback.renderer_busy()


def test_naming_a_warmup_does_not_hold_play_and_launch_rechecks_intent(browser, monkeypatch):
    warm = browser.rca_warmup
    peer = gpu_prepare.Playback(warm.cache)
    assert warm.admit() and not peer.renderer_busy()
    peer.announce()
    job = item('test').job
    warm.current = job
    warm.urgent['restore'] = job
    monkeypatch.setattr(shader_warmup, 'base', lambda cls: pytest.fail('started a renderer during playback'))
    try:
        warm._launch()
        assert warm.current is None and warm.queue == [job] and warm.urgent == {'restore': job}
    finally:
        peer.paused()
