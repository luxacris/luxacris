# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The shader pack in a plain mpv (scripts/build_shader_pack.py, docs/user-guide/shader-pack.md): each file
compiles and runs on Vulkan and Direct3D 11, and the sample mpv.conf picks a video's shaders by its format
and runs them. The mpv is the tests' one, the player's build (tests/conftest.py; LUXACRIS_MPV picks another,
mpv as published among them). Every run is luxacris.mpv_probe's: a window that is never shown, no
audio output, muted (docs/dev/testing.md). LUXACRIS_INTEGRATION=1; one representative file per plugin in the
tier, every file with LUXACRIS_RELEASE_TESTS=1 (before a release)."""
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / 'scripts'))      # after tests/: scripts/ has a golden_frames.py of its own
import build_shader_pack as B  # noqa: E402
import golden_frames as G  # noqa: E402

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Windows: mpv_probe renders into a hidden Win32 window')]

APIS = ('vulkan', 'd3d11')
CONF_APIS = (*APIS, 'opengl')
# One file per plugin and form in the tier; the rest are marked release.
TIER = {'luxacris-denoise-1920x1080-8bit-medium.glsl', 'luxacris-restore-3840x2160-10bit-hdr-detail.glsl',
        'luxacris-deband-10bit-quality.glsl', 'luxacris-chroma-top-left-double-1280x720.glsl',
        'luxacris-chroma-top-left-double-1280x720-vulkan.glsl',
        'luxacris-double-movie-1280x720-8bit-sdr.glsl', 'luxacris-double-movie-1280x720-8bit-sdr-vulkan.glsl',
        'luxacris-upscale.glsl', 'luxacris-downscale-pq.glsl',
        'luxacris-sharpen-medium-pq-hdr.glsl', 'luxacris-dither-8bit.glsl'}
# The plugins whose run waits for every pass name in the file (the others: wanted())
ALL_PASSES = ('denoise', 'restore', 'deband', 'double', 'sharpen', 'dither')
SITING_TAGS = {'left': 'C420mpeg2', 'top-left': 'C420paldv', 'centre': 'C420jpeg'}    # y4m's chroma sitings
LOCATIONS = {'C420mpeg2': 'mpeg2/4/h264', 'C420paldv': 'uhd', 'C420jpeg': 'mpeg1/jpeg'}


@pytest.fixture(scope='module')
def pack(tmp_path_factory):
    dist, _ = B.build(tmp_path_factory.mktemp('pack'), '0.0.0', package=False)
    return dist


@pytest.fixture(scope='module')
def inputs(tmp_path_factory):
    folder, made = tmp_path_factory.mktemp('inputs'), {}

    def get(w, h, bits=8, tag=None):
        tag = tag or ('C420mpeg2' if bits == 8 else f'C420p{bits}')
        key = (w, h, bits, tag)
        if key not in made:
            made[key] = y4m(folder / f'{w}x{h}-{bits}-{tag}.y4m', w, h, bits, tag)
        return made[key]
    return get


@pytest.fixture(scope='module')
def caches(tmp_path_factory):
    """A fresh shader cache per API for this run: each program compiles here once, the files that share it reuse it."""
    return {api: tmp_path_factory.mktemp(f'cache-{api}') for api in CONF_APIS}


def y4m(path, w, h, bits, tag, frames=2):
    """A 4:2:0 y4m: a ramp above, stripes below, a gentle chroma ramp; `tag` its chroma siting and depth."""
    top, mid = (1 << bits) - 1, 1 << (bits - 1)
    size = 1 if bits == 8 else 2

    def row(values):
        return b''.join(v.to_bytes(size, 'little') for v in values)
    ramp = row([round((0.1 + 0.8 * x / max(w - 1, 1)) * top) for x in range(w)])
    stripes = [row([top * 4 // 5 if (x // 12 + k) % 2 else top // 5 for x in range(w)]) for k in (0, 1)]
    luma = b''.join(ramp if y < h // 2 else stripes[(y // 12) % 2] for y in range(h))
    cw, ch = (w + 1) // 2, (h + 1) // 2
    u = row([mid + round((x / cw - 0.5) * 0.2 * top) for x in range(cw)]) * ch
    v = row([mid] * cw) * ch
    with open(path, 'wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 {tag}\n'.encode())
        for _ in range(frames):
            out.write(b'FRAME\n' + luma + u + v)
    return Path(path)


def plan(s, api):
    """(input (w, h, bits, tag), window, mpv options, the files to run in their order, its own as None) of a
    pack file: a video it is made for, in a window where its passes run on `api`."""
    from luxacris import doubler
    w, h, bits, signal = tuple(s.source) + (0, 0, 8, 'sdr')[len(s.source):]
    preset = s.kwargs.get('preset')
    if s.plugin in ('denoise', 'restore'):
        return (w, h, bits, None), (640, 360), G.TAG_PQ if signal == 'pq' else None, (None,)
    if s.plugin == 'deband':
        return (1920, 1080, s.source[2], None), (640, 360), None, (None,)
    if s.plugin == 'double':
        return (w, h, bits, None), (2 * w, 2 * h), None, (None,)
    if s.plugin == 'chroma':
        if s.kwargs.get('doubled'):         # its form for Double: before Double, at twice the size
            double = B.double_file(B.Format(w, h, 8, 'sdr'), api=doubler.layout(api))
            return (w, h, 8, SITING_TAGS[preset]), (2 * w, 2 * h), None, (None, double)
        return (640, 360, 8, SITING_TAGS[preset]), (640, 360), None, (None,)
    if s.plugin == 'upscale':
        return (640, 360, 8, None), (1280, 720), None, (None,)
    if s.plugin == 'downscale':
        tag = {'pq': G.TAG_PQ, 'hlg': G.TAG_HLG}.get(preset)
        return (1280, 720, 10 if tag else 8, None), (640, 360), tag, (None,)
    if s.plugin == 'sharpen':
        hdr = preset.endswith('-hdr')
        return (640, 360, 10 if hdr else 8, None), (640, 360), G.TAG_PQ if hdr else None, (None,)
    return (640, 360, 8, None), (640, 360), None, (None,)      # dither


def wanted(s, path, size):
    """The pass names the run waits for on a video of `size`: every pass (of a Deband bundle, those of that
    size), or Chroma's for its form, or the plugin's prefix."""
    from luxacris import chroma
    from luxacris.user_shaders import descriptions
    if s.plugin == 'deband':
        return tuple(d for d in dict.fromkeys(descriptions(path)) if d.startswith(f'{B.deband.PASS_PREFIX}{size[0]}x{size[1]} '))
    if s.plugin in ALL_PASSES:
        return tuple(dict.fromkeys(descriptions(path)))
    if s.plugin == 'chroma':
        return chroma.passes(bool(s.kwargs.get('doubled')))
    return G.wanted_passes(path)


def run(api, source, window, args, cache, passes, extra=(), properties=()):
    from luxacris import mpv_probe
    options = ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--ytdl=no', '--start=0.04', *G.PLAIN,
               f'--gpu-shader-cache-dir={cache}', *extra, *args]
    return mpv_probe.run(G.mpv_exe(), source, options, size=window, passes=passes, paused=True, timeout=240,
                         properties=(*mpv_probe.PROPERTIES, *properties))


def check(result, api, passes):
    """mpv rendered on `api`, logged no shader problem and ran every pass in `passes` (reason 'passes': the
    probe waited until vo-passes named each)."""
    from luxacris import mpv_probe
    from luxacris.gpu_context import context_api
    problems = [line for line in result.get('output', []) if 'shader' in line.lower() or 'error' in line.lower()]
    assert result.get('reason') == 'passes', (result.get('reason'), passes, result.get('output'))
    seen = {desc for _, desc, *_ in mpv_probe.pass_times(result.get('vo-passes'))}
    assert result.get('passes-seen') is True, [p for p in passes if not any(p in d for d in seen)]  # not the timeout
    assert result.get('exit') == 0, result.get('output')
    assert context_api(result.get('current-gpu-context')) == api, result.get('current-gpu-context')
    assert not problems, problems


def test_the_mpv_is_there():
    """The runs below use the tests' mpv (golden_frames.mpv_version names the build)."""
    assert os.path.isfile(G.mpv_exe()), G.mpv_exe()
    print(G.mpv_version())


def runs_on(s, api):
    """Double's Vulkan files run on Vulkan (doubler.layout); every other file, Double's other layout among
    them (the player's on any API but Vulkan, and before the API is known), on both."""
    from luxacris import doubler
    return s.plugin != 'double' or s.kwargs['api'] in ('', doubler.layout(api))


FILES = [pytest.param(api, s.name, id=f'{api}-{s.name}', marks=() if s.name in TIER else pytest.mark.release)
         for api in APIS for s in B.shaders() if runs_on(s, api)]


@pytest.mark.parametrize('api, name', FILES)
def test_each_file_compiles_and_runs(api, name, pack, inputs, caches):
    s = next(x for x in B.shaders() if x.name == name)
    (w, h, bits, tag), window, tag_args, order = plan(s, api)
    paths = [pack / B.SHADERS / (n or name) for n in order]
    passes = tuple(p for n, x in zip(order, paths) for p in (wanted(s, x, (w, h)) if n is None else G.wanted_passes(x)))
    args = ['--glsl-shaders=' + os.pathsep.join(str(p) for p in paths)]
    if s.plugin == 'dither':
        args.append(f'--dither-depth={s.kwargs["preset"]}')
    if tag_args:
        args.append(tag_args)
    if s.plugin == 'sharpen' and s.kwargs.get('output') == 'pq' or s.plugin == 'downscale' and tag_args:
        args += list(G.PQ_OUT)
    result = run(api, inputs(w, h, bits, tag), window, args, caches[api], passes)
    check(result, api, passes)
    assert [str(p) for p in paths] == [str(Path(x)) for x in result.get('glsl-shaders') or []]


# The sample mpv.conf: case: (the auto profile it picks, input, window, the plugins whose passes show, the
# output profile's lines turned on)
CONF_CASES = {
    # 1280x720 left-sited in a window twice its size: Restore, Deband, Chroma's form for Double, Double
    '720p-doubled': ('luxacris-1280x720-8bit-sdr-left', (1280, 720, 8, 'C420mpeg2'), (2560, 1440),
                     ('restore', 'deband', 'chroma', 'double'), False),
    # 3840x2160 top-left (UHD's siting) in a smaller window: Restore, Deband, Chroma, Downscale
    'uhd-shrunk': ('luxacris-3840x2160-8bit-sdr-top-left', (3840, 2160, 8, 'C420paldv'), (1280, 720),
                   ('restore', 'deband', 'chroma', 'downscale'), False),
    # 640x360 centre-sited, a size of its own, enlarged: Chroma and Upscale (no Restore made for it)
    'other-enlarged': ('luxacris-other-8bit-sdr-centre', (640, 360, 8, 'C420jpeg'), (1280, 720),
                       ('chroma', 'upscale'), False),
    # 1920x1080 at its size, Sharpen and Dither turned on as the conf says: they run after the rest
    '1080p-output': ('luxacris-1920x1080-8bit-sdr-left', (1920, 1080, 8, 'C420mpeg2'), (1920, 1080),
                     ('restore', 'deband', 'chroma', 'sharpen', 'dither'), True),
}


def conf_file(pack, tmp_path, output=False):
    """The sample conf with its paths moved from ~~/ to the pack's folder (without a config folder mpv
    cannot resolve ~~/), and with `output` its output profile's lines turned on."""
    text = (pack / B.CONF).read_text(encoding='utf-8')
    conf = tmp_path / 'mpv.conf'
    conf.write_text((turned_on(text) if output else text).replace(f'~~/{B.SHADERS}', (pack / B.SHADERS).as_posix()),
                    encoding='utf-8')
    return conf


def profile_files(pack, profile, api, output=False, *, has_double=False):
    """The files an auto profile appends in order on the selected renderer."""
    from luxacris import doubler
    table = {name: lines for name, _, lines in B.profiles()}
    layout = doubler.layout(api)
    if api == 'opengl':
        layout = 'opengl' if has_double else 'vulkan'
    if layout:
        profile = f'{profile}-{layout}'
    if output:
        table[B.OUTPUT] = [x.removeprefix('#') for x in table[B.OUTPUT]]
    return [x.split('=', 1)[1].replace(f'~~/{B.SHADERS}', (pack / B.SHADERS).as_posix())
            for x in B.expanded(profile, table) if x.startswith('glsl-shaders-append=')]


def conf_passes(files, running, size):
    """The passes of the files of `running` (plugins) on a video of `size`; Chroma's form for Double runs its
    passes for Double only where Double runs (else its plain ones)."""
    from luxacris import chroma
    shader = {s.name: s for s in B.shaders()}
    by_plugin = {shader[Path(f).name].plugin: f for f in files}
    return tuple(p for plugin in running for p in (
        chroma.passes('double' in running) if plugin == 'chroma'
        else wanted(shader[Path(by_plugin[plugin]).name], by_plugin[plugin], size)))


def turned_on(text):
    """The conf with the output profile's lines turned on (their # removed), as its first lines say."""
    out, section = [], None
    for line in text.split(chr(10)):
        if line.startswith('['):
            section = line
        out.append(line[1:] if section == f'[{B.OUTPUT}]' and line.startswith('#') else line)
    return chr(10).join(out)


@pytest.mark.parametrize('api', CONF_APIS)
@pytest.mark.parametrize('case', CONF_CASES)
def test_the_sample_conf_picks_and_runs_the_shaders_of_a_video(api, case, pack, inputs, caches, tmp_path):
    """mpv reads the conf as written, applies the one auto profile made for the video and the GPU API,
    and runs its shaders, in the order the profile and the profiles it
    names append them."""
    profile, (w, h, bits, tag), window, running, output = CONF_CASES[case]
    conf = conf_file(pack, tmp_path, output)
    files = profile_files(pack, profile, api, output, has_double=case in ('720p-doubled', '1080p-output'))
    passes = conf_passes(files, running, (w, h))
    result = run(api, inputs(w, h, bits, tag), window, [], caches[api], passes, extra=[f'--include={conf}'])
    assert (result.get('video-params') or {}).get('chroma-location') == LOCATIONS[tag]
    check(result, api, passes)
    assert [Path(x).as_posix() for x in result.get('glsl-shaders') or []] == files


# A format change within the file: one clip (an mpv EDL of two parts) whose first part is 10-bit 1280x720
# (the profile for other sizes at 10 bits, no Restore) and whose second is 8-bit 1280x720 SDR (Restore made
# for it); both left-sited (the 10-bit part's siting is unknown, shown as left). Once the first part's
# profile is applied, the script seeks into the second part.
SWITCH_LUA = """
local done = false
mp.observe_property('glsl-shaders', 'native', function(_, value)
  if done or not value or #value == 0 then return end
  done = true
  mp.set_property_native('user-data/luxacris-test/before', value)
  mp.add_timeout(0.5, function() mp.commandv('seek', '0.125', 'absolute', 'exact') end)
end)
"""


def edl(*parts):
    """An mpv EDL of whole files, in order (each path given with its length: any character is allowed)."""
    return 'edl://' + ';'.join(f'%{len(str(x).encode("utf-8"))}%{x}' for x in parts)


@pytest.mark.parametrize('api', CONF_APIS)
def test_a_format_change_mid_file_gets_the_new_formats_profile(api, pack, inputs, caches, tmp_path):
    """The first format's auto profile applies; once the format changes within the file, mpv restores what
    it set and applies the new format's: its shaders, and none of the first's, run."""
    conf = conf_file(pack, tmp_path)
    script = tmp_path / 'switch.lua'
    script.write_text(SWITCH_LUA, encoding='utf-8')
    before = profile_files(pack, 'luxacris-other-10bit-sdr-left', api)
    after = profile_files(pack, 'luxacris-1280x720-8bit-sdr-left', api, has_double=True)
    passes = conf_passes(after, ('restore', 'deband', 'chroma'), (1280, 720))
    clip = edl(inputs(1280, 720, 10).as_posix(), inputs(1280, 720, 8).as_posix())
    result = run(api, clip, (1280, 720), [], caches[api], passes,
                 extra=[f'--include={conf}', f'--script={script}'], properties=('user-data/luxacris-test/before',))
    assert [Path(x).as_posix() for x in result.get('user-data/luxacris-test/before') or []] == before
    assert (result.get('video-params') or {}).get('pixelformat') == 'yuv420p'
    check(result, api, passes)
    assert [Path(x).as_posix() for x in result.get('glsl-shaders') or []] == after
