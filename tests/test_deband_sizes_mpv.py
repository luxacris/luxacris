# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deband's programs serve every video size of a compile class (pmp_deband.compile_class), in a real mpv.
Run with LUXACRIS_INTEGRATION=1 on Windows.

mpv renders in a window that is never shown (luxacris.mpv_probe), with a shader cache of the test's own. A
video of one size plays with its Deband file, then a video of another size with its own file; mpv's log says
what libplacebo translated and compiled for each.
"""
import json
import os
import re

import pytest

from golden_frames import PLAIN, banded, mpv_exe, write_y4m
from luxacris import mpv_probe, pmp_deband, rca
from luxacris.user_shaders import descriptions

pytestmark = [pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv'),
              pytest.mark.integration]

WINDOW = (640, 360)                 # both clips are enlarged in it: libplacebo's own passes are the same for both
FIRST, SECOND = (320, 180), (479, 269)
# A size of Restore's other compile class (rca.compile_class: above 1920x1088) and of Deband's same one, with a
# window that enlarges it too
LARGE, LARGE_WINDOW = (1936, 1096), (2560, 1440)
# libplacebo's "Spent X ms translating ..." lines: a program made anew (GLSL to SPIR-V; on Direct3D 11 then to
# HLSL and to DXBC). One served by the cache is not translated: Vulkan still logs "compiling shader" and
# "creating pipeline" for it, in well under a millisecond (measured).
MADE = re.compile(r'Spent ([\d.]+) ms translating')


class Made(list):
    """The milliseconds of each program a play made anew, and the shader files the play loaded, in order."""
    files = ()


def play(folder, api, size, preset=None, tag='', restore=False, bits=8, window=WINDOW):
    """Play a banded clip of `size` and `bits` once on the cache in `folder`, with its Deband file for `preset`
    (None: without Deband), after its Restore file with `restore`, until every pass of the files has run: the
    milliseconds of each program libplacebo made anew, with the files loaded (Made). The probe also ends when
    its wait for the passes runs out, so that every pass was seen is asserted, not only how it ended."""
    w, h = size
    clip = folder / f'{w}x{h}-{bits}.y4m'
    if not clip.exists():
        write_y4m(clip, banded(w, h, (1 << bits) - 1, 3 << (bits - 8)), bits=bits)
    cache = folder / 'gpu'
    cache.mkdir(exist_ok=True)
    log = folder / f'{api}-{w}x{h}-{bits}-{"restore-" if restore else ""}{preset}{tag}.log'
    args = ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--ytdl=no', *PLAIN, '--gpu-shader-cache=yes',
            f'--gpu-shader-cache-dir={cache}']
    shaders = []
    if restore:
        shaders.append(rca.shader_file(rca.VideoFormat(w, h, bits, (2, 2)), 'detail', folder / 'shaders'))
    if preset:
        shaders.append(pmp_deband.shader_file(pmp_deband.VideoFormat(w, h, bits, (2, 2)), preset, folder / 'shaders'))
        assert len(descriptions(shaders[-1])) == 10
    passes = tuple(desc for shader in shaders for desc in descriptions(shader))
    if shaders:
        args.append('--glsl-shaders=' + ';'.join(str(shader) for shader in shaders))
    result = mpv_probe.run(mpv_exe(), clip, args, size=window, passes=passes, paused=True, timeout=180, log_file=log)
    assert result.get('reason') == 'passes' and result.get('passes-seen'), (
        result.get('reason'), result.get('passes-seen'), result.get('failed'), result.get('output'))
    made = Made(float(ms) for ms in MADE.findall(log.read_text(encoding='utf-8', errors='replace')))
    made.files = tuple(shaders)
    return made


def deband_passes(shader):
    """How many passes of `shader` are Deband's, when all of them are (else 0)."""
    descs = descriptions(shader)
    return len(descs) if all(desc.startswith(pmp_deband.PASS_PREFIX) for desc in descs) else 0


def test_a_play_whose_passes_never_ran_is_no_reading(tmp_path, monkeypatch):
    """The probe ends with 'passes' also when its wait for them ran out: such a play made no program, as a play
    served by the cache does, so it stops the test instead of counting as one."""
    monkeypatch.setattr(mpv_probe, 'run', lambda *args, **kwargs: {'reason': 'passes', 'passes-seen': False})
    with pytest.raises(AssertionError):
        play(tmp_path, 'vulkan', FIRST, 'quality')
    seen = []

    def run(mpv, clip, args, log_file=None, **kwargs):
        seen.append(kwargs['passes'])
        log_file.write_text('Spent 1.5 ms translating GLSL\n', encoding='utf-8')
        return {'reason': 'passes', 'passes-seen': True}
    monkeypatch.setattr(mpv_probe, 'run', run)
    made = play(tmp_path, 'vulkan', FIRST, 'quality')
    assert made == [1.5] and len(seen[0]) == 10 and len(made.files) == 1 and deband_passes(made.files[0]) == 10
    restore = rca.shader_file(rca.VideoFormat(*FIRST, 8, (2, 2)), 'detail', tmp_path / 'shaders')
    assert descriptions(restore) and deband_passes(restore) == 0        # Restore's passes are not Deband's


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_a_video_of_another_size_runs_the_programs_made_for_the_first(api, tmp_path):
    """With the programs of one video in the cache, a video of another size (odd, its chroma rounded up) makes
    none anew with the same preset: its file differs in its size only, which no program holds. Another preset
    is other programs, made anew: the count does tell."""
    for size in (FIRST, SECOND):        # libplacebo's own passes first, so what follows is Deband's alone
        play(tmp_path, api, size)
        assert play(tmp_path, api, size, tag='-again') == []
    first = play(tmp_path, api, FIRST, 'quality')
    second = play(tmp_path, api, SECOND, 'quality')
    other = play(tmp_path, api, SECOND, 'compressed')
    print(json.dumps({'api': api, 'first': [len(first), round(sum(first), 1)],
                      'second': [len(second), round(sum(second), 1)], 'other': [len(other), round(sum(other), 1)]}))
    # each play loaded one file, Deband's ten passes: a play without them would make no program either
    assert [(len(made.files), deband_passes(made.files[0])) for made in (first, second, other)] == [(1, 10)] * 3
    assert len(first) >= 10             # at least a program a pass
    assert second == [], second
    assert len(other) >= 10


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_after_restore_a_video_of_its_other_class_runs_the_programs_made_for_the_first(api, tmp_path):
    """Restore before Deband, 10-bit: the warm-up's pair is made with Restore's 1920x1080 class
    (shader_warmup.deband_class), and a video of Restore's 3840x2160 class runs Restore's other programs before
    Deband. Deband's own are the same after either: with Restore's programs for both sizes in the cache and the
    pair's for the first, the pair makes none anew for the second. Another preset does. That Restore's other
    class ran before Deband is read too: its programs for the second size are made anew after the first size's,
    and the pair for the second size loads that same Restore file, then Deband's."""
    classes = [(rca.compile_class(rca.VideoFormat(*size, 10)), pmp_deband.compile_class(pmp_deband.VideoFormat(*size, 10)))
               for size in (FIRST, LARGE)]
    assert classes[0][0] != classes[1][0] and classes[0][1] == classes[1][1]
    look = {'bits': 10, 'window': LARGE_WINDOW}
    restores, files = {}, {}
    for size in (FIRST, LARGE):         # libplacebo's own passes, then Restore's: what follows is Deband's alone
        play(tmp_path, api, size, **look)
        assert play(tmp_path, api, size, tag='-again', **look) == []
        made = play(tmp_path, api, size, restore=True, **look)
        restores[size], (files[size],) = len(made), made.files
        assert play(tmp_path, api, size, tag='-again', restore=True, **look) == []
    assert all(restores.values()), restores     # the second size's Restore is not served by the first's programs
    assert files[FIRST] != files[LARGE]
    first = play(tmp_path, api, FIRST, 'quality', restore=True, **look)
    second = play(tmp_path, api, LARGE, 'quality', restore=True, **look)
    other = play(tmp_path, api, LARGE, 'compressed', restore=True, **look)
    print(json.dumps({'api': api, 'restore': True, 'restores': list(restores.values()),
                      'first': [len(first), round(sum(first), 1)],
                      'second': [len(second), round(sum(second), 1)], 'other': [len(other), round(sum(other), 1)]}))
    # each pair loaded the Restore file its size's priming play made programs for, then Deband's ten passes
    for made, size in ((first, FIRST), (second, LARGE), (other, LARGE)):
        assert len(made.files) == 2 and made.files[0] == files[size] and deband_passes(made.files[1]) == 10, made.files
    assert len(first) >= 10
    assert second == [], second
    assert len(other) >= 10
