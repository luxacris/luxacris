# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Build the shader pack for other mpv players (docs/user-guide/shader-pack.md): every plugin shader
that runs in a plain mpv (gpu-next, glsl-shaders), a sample mpv.conf that picks them per video, the
pack's README, the licence texts and the source offer, zipped for a release.

    python scripts/build_shader_pack.py                      # dist/shader-pack/LuxAcris-Shader-Pack-<version>.zip
    python scripts/build_shader_pack.py --out DIR --no-zip   # the folder only

The shaders are the player's own text: luxacris.plugin_shaders makes each, as for the test pack and
the golden frames, and Deband's bundles are the ones `python -m luxacris.pmp_deband --release` writes.
Only a header gains lines, where its generator writes none: a title (Sharpen, Dither) and the source
line (Restore, Double, Sharpen, Dither); the passes are byte for byte the player's (pack_text).
What runs only in the player, and why, is PLAYER_ONLY and PLAYER_ONLY_FORMS.
"""
import argparse
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from luxacris import chroma, doubler, plugin_shaders  # noqa: E402
from luxacris.gpu_context import CONTEXTS  # noqa: E402
from luxacris.pmp_deband import shader as deband  # noqa: E402
from luxacris.pmp_deband.__main__ import CONDITIONS as PIXEL_FORMATS  # noqa: E402
from luxacris.shader_write import COPYRIGHT, SPDX_TAG, passes, read_header  # noqa: E402

NAME = 'LuxAcris-Shader-Pack'
README = ROOT / 'docs' / 'user-guide' / 'shader-pack.md'      # the pack's README.md (CC-BY-4.0)
SOURCE_OFFER = ROOT / 'installer' / 'shader-pack-source-offer.txt'
SOURCE_LINE = deband.LICENCE.split('\n')[-1]        # the GPL generators' own source line
# The licence texts the pack carries (REUSE.toml and NOTICE say which file has which).
LICENCE_FILES = {'LICENSES/GPL-3.0-only.txt': 'LICENSES/GPL-3.0-only.txt',
                 'LICENSES/Apache-2.0.txt': 'LICENSES/Apache-2.0.txt',
                 'LICENSES/CC-BY-4.0.txt': 'LICENSES/CC-BY-4.0.txt',
                 'NOTICE': 'NOTICE'}
SHADERS = 'shaders'          # the folder of the pack and of mpv's config folder (~~/shaders/)
CONF = 'mpv.conf'
FIXED_TIME = (1980, 1, 1, 0, 0, 0)      # every zip entry's time: the same inputs give the same zip

# ---------------------------------------------------------------- what is in the pack

# The plugins whose shaders are in the pack, in the player's stage order (config.PIPELINE).
PLUGINS = ('denoise', 'restore', 'deband', 'chroma', 'double', 'upscale', 'downscale', 'sharpen', 'dither')
# The plugins that run only in the player, and why, in what they do (the README's "Player only").
PLAYER_ONLY = {
    'motion': 'It needs the player\'s own playback; mpv alone cannot run it.',
}
# Forms of plugins in the pack that run only in the player.
PLAYER_ONLY_FORMS = {
    'Double Max': 'It runs only on matrix cores: the player turns it on after checking the GPU (Vulkan, on a '
                  'GPU it knows).',
    'Double Stream': 'Its strength follows the Restore choice the player makes for each video, and the player '
                     'turns part of Restore off while it runs.',
    'Matrix-core forms of Restore and Double': 'Faster forms the player runs on Vulkan on a GPU it knows; the '
                                               "pack's files give nearly the same picture, on any GPU.",
    'Denoise after the Dolby Vision enhancement layer': 'The player chooses it when it adds the layer to the '
                                                        'picture itself.',
    'Denoise Temporal': "It reads the next frame, which only the player's own mpv build gives.",
    'Auto': 'The player picks per video: whether Restore and Deband run and how strongly, Sharpen by the kind of source, '
            'Dither by frame rate and output depth. The sample mpv.conf uses fixed choices.',
}
# Denoise's levels in the pack (denoise.STRENGTHS without Temporal's: PLAYER_ONLY_FORMS).
DENOISE_LEVELS = ('medium', 'strong')
# The Double models in the pack (doubler.MODELS' keys); the rest are PLAYER_ONLY_FORMS.
DOUBLE_MODELS = ('clean',)
DOUBLE_LABEL = {'clean': 'movie'}
# Two files per shader. On OpenGL only Chroma uses the one with the Vulkan suffix.
API_SUFFIXES = ('', 'vulkan')
CHROMA_VK = tuple(name for name in CONTEXTS if chroma.layout(name))
DOUBLE_VK = tuple(name for name in CONTEXTS if doubler.layout(name))

# The formats the sample mpv.conf has shaders made for (Restore, Denoise and Double act only on the size
# they are made for, Restore, Deband and Double only at their bit depth): 4:2:0 video, 8 and 10 bits.
SIGNALS = ('sdr', 'pq', 'hlg')          # sdr: any transfer but PQ and HLG (mpv's video-params/gamma)
SITINGS = tuple(chroma.SITINGS)        # chroma.LOCATIONS: which of mpv's chroma locations is which


@dataclass(frozen=True)
class Format:
    width: int          # 0: every other size (no size-specific shader)
    height: int
    bits: int
    signal: str

    @property
    def name(self):
        size = f'{self.width}x{self.height}' if self.width else 'other'
        return f'luxacris-{size}-{self.bits}bit-{self.signal}'

    @property
    def size(self):
        return f'{self.width}x{self.height}'

    @property
    def doubles(self):
        return self.signal == 'sdr' and (self.width, self.height) in DOUBLED


SIZED = (Format(1280, 720, 8, 'sdr'), Format(1920, 1080, 8, 'sdr'), Format(1920, 1080, 10, 'sdr'),
         Format(3840, 2160, 8, 'sdr'), Format(3840, 2160, 10, 'sdr'), Format(3840, 2160, 10, 'pq'),
         Format(3840, 2160, 10, 'hlg'))
OTHER = (Format(0, 0, 8, 'sdr'), Format(0, 0, 10, 'sdr'), Format(0, 0, 10, 'pq'), Format(0, 0, 10, 'hlg'))
FORMATS = SIZED + OTHER
DOUBLED = ((1280, 720), (1920, 1080))      # sources Double enlarges in the sample (2x and more on a 4K screen)
DOWNSCALE = {'sdr': 'bt.1886', 'pq': 'pq', 'hlg': 'hlg'}     # Downscale's generator option per signal
# The SDR transfers (mpv's video-params/gamma) whose curve the SDR Downscale file is: BT.1886's (gamma 2.4).
# SDR video with any other transfer gets its format's shaders without Downscale (the transfer group
# OTHER_TRANSFERS) and shrinks with mpv's own scaler: a profile that adds Downscale for each curve would lose
# it when the format's profile is restored on a format change, and the BT.1886 file never runs on another
# curve.
SDR_DOWNSCALE = ('bt.1886', 'gamma2.4')
OTHER_TRANSFERS = 'other-transfers'

# What the sample mpv.conf runs (the player's defaults where they are fixed; Auto's usual picks).
CONF_PRESETS = {'restore': 'detail', 'deband': 'quality', 'denoise': 'medium'}
SHARPEN_DEFAULT, DITHER_DEFAULT = 'medium', 8      # the output profile's lines


@dataclass(frozen=True)
class Shader:
    """One file of the pack: its name in shaders/, the plugin and how to make it."""
    name: str
    plugin: str
    source: tuple = ()          # plugin_shaders.Source's fields
    kwargs: dict = field(default_factory=dict, hash=False, compare=False)
    title: str = ''             # the title the pack adds where the generator writes none

    def generate(self, folder):
        """The generator's text: plugin_shaders.shader_file, as the player makes it, or a Deband bundle."""
        if self.plugin == 'deband':
            return deband.bundle(deband.BUNDLE_SIZES, self.source[2], preset=self.kwargs['preset'])
        path = plugin_shaders.shader_file(self.plugin, plugin_shaders.Source(*self.source), folder, **self.kwargs)
        return Path(path).read_text(encoding='utf-8')


def denoise_file(f, strength):
    return f'luxacris-denoise-{f.size}-{f.bits}bit-{strength}.glsl'


def restore_file(f, preset):
    return f'luxacris-restore-{f.size}-{f.bits}bit-{"sdr" if f.signal == "sdr" else "hdr"}-{preset}.glsl'


def deband_file(bits, preset):
    return f'luxacris-deband-{bits}bit-{preset}.glsl'


def chroma_file(siting, doubled=None, api=''):
    size = f'-double-{doubled[0]}x{doubled[1]}' if doubled else ''
    return f'luxacris-chroma-{siting}{size}{"-" + api if api else ""}.glsl'


def double_file(f, model='clean', api=''):
    return f'luxacris-double-{DOUBLE_LABEL[model]}-{f.size}-{f.bits}bit-{f.signal}{"-" + api if api else ""}.glsl'


def downscale_file(signal):
    return f'luxacris-downscale-{signal}.glsl'


UPSCALE_FILE = 'luxacris-upscale.glsl'
SHARPEN_OUTPUTS = {'sdr': ('sdr', ''), 'pq': ('pq', ''), 'pq-hdr': ('pq', '-hdr')}   # name: (output, preset suffix)


def sharpen_file(strength, output):
    return f'luxacris-sharpen-{strength}-{output}.glsl'


def dither_file(bits):
    return f'luxacris-dither-{bits}bit.glsl'


def shaders():
    """Every file of the pack, in stage order."""
    from luxacris import denoise, rca, sharpen
    out = []
    plane_formats = list(dict.fromkeys((f.width, f.height, f.bits) for f in SIZED))
    for w, h, bits in plane_formats:
        f = Format(w, h, bits, 'sdr')
        out += [Shader(denoise_file(f, s), 'denoise', (w, h, bits), {'preset': s}) for s in DENOISE_LEVELS]
    for f in dict.fromkeys(Format(x.width, x.height, x.bits, 'sdr' if x.signal == 'sdr' else 'pq') for x in SIZED):
        out += [Shader(restore_file(f, p), 'restore', (f.width, f.height, f.bits, f.signal), {'preset': p})
                for p in rca.PRESETS]
    out += [Shader(deband_file(bits, p), 'deband', (0, 0, bits), {'preset': p})
            for bits in sorted({f.bits for f in FORMATS}) for p in deband.PRESETS]
    for siting in SITINGS:
        for api in API_SUFFIXES:
            options = {'preset': siting, 'api': api}
            out.append(Shader(chroma_file(siting, api=api), 'chroma', (0, 0), options))
            out += [Shader(chroma_file(siting, size, api), 'chroma', size, dict(options, doubled=True))
                    for size in DOUBLED]
    out += [Shader(double_file(f, m, api), 'double', (f.width, f.height, f.bits, f.signal), {'preset': m, 'api': api})
            for f in SIZED if f.doubles for m in DOUBLE_MODELS for api in API_SUFFIXES]
    out.append(Shader(UPSCALE_FILE, 'upscale', (0, 0)))
    out += [Shader(downscale_file(s), 'downscale', (0, 0), {'preset': DOWNSCALE[s]}) for s in SIGNALS]
    for strength in sharpen.STRENGTHS:
        for name, (output, suffix) in SHARPEN_OUTPUTS.items():
            what = 'HDR video on a PQ output' if suffix else {'sdr': 'an SDR output', 'pq': 'a PQ output'}[output]
            out.append(Shader(sharpen_file(strength, name), 'sharpen', (0, 0),
                              {'preset': strength + suffix, 'output': output},
                              f'// Lux Acris Sharpen ({strength}) for {what}.'))
    out += [Shader(dither_file(b), 'dither', (0, 0), {'preset': str(b)},
                   f'// Lux Acris Dither for {"an" if b == 8 else "a"} {b}-bit output.') for b in (8, 10)]
    return out


def pack_text(text, title=''):
    """The generator's text with the header lines the pack carries on every file: a title (`title`, where
    the header has no `// Lux Acris` line) and the source line, after the generator's own leading lines
    (licence, copyright, title) and before the hook-interface fields. The passes stay as they are."""
    head, body = text[:len(text) - len(passes(text))], passes(text)
    lines = head.split('\n')
    i = next(n for n, line in enumerate(lines) if line.startswith('// LuxAcris-Hook-Interface:'))
    add = []
    if title and not any(line.startswith('// Lux Acris ') for line in lines[:i]):
        add.append(title)
    if SOURCE_LINE not in lines[:i]:
        add.append(SOURCE_LINE)
    return '\n'.join(lines[:i] + add + lines[i:]) + body


# ---------------------------------------------------------------- the sample mpv.conf

def _p(name):
    return f'p["video-params/{name}"]'


def size_condition(f):
    """mpv's video size within the planes the shaders accept (the size, up to 63 pixels more: hook_gate)."""
    w, h = _p('w'), _p('h')
    return (f'{w} and {w} >= {f.width} and {w} < {f.width + 64} and {h} >= {f.height} and {h} < {f.height + 64}')


def signal_condition(signal):
    g = _p('gamma')
    if signal == 'sdr':
        return f'{g} ~= "pq" and {g} ~= "hlg"'
    return f'{g} == "{signal}"'


def api_condition(api, doubles):
    """OpenGL needs its own profile only where Double has a file. Until mpv names
    a known context the unsuffixed files apply."""
    names = CHROMA_VK
    if doubles and api:
        names = DOUBLE_VK if api == 'vulkan' else [n for n in CHROMA_VK if n not in DOUBLE_VK]
    condition = ' or '.join(f'p["current-gpu-context"] == "{name}"' for name in names)
    return f'({condition})' if api else f'not ({condition})'


def siting_condition(siting):
    location = f'({_p("chroma-location")} or "unknown")'
    return ' or '.join(f'{location} == "{name}"' for name, where in chroma.LOCATIONS.items() if where == siting)


def format_condition(f):
    """The Lua condition of a format (pixel format, signal, size), without the siting."""
    if f.width:
        size = size_condition(f)
    else:
        sized = [size_condition(x) for x in SIZED if (x.bits, x.signal) == (f.bits, f.signal)]
        size = 'not (' + ' or '.join(f'({s})' for s in sized) + ')'
    return (f'{_p("pixelformat")} and ({PIXEL_FORMATS[f.bits]}) and ({signal_condition(f.signal)}) and ({size})')


def plane_shaders(f):
    """(file, active) of a format's plane shaders, in stage order: Denoise is off by default."""
    out = []
    if f.width:
        out.append((denoise_file(f, CONF_PRESETS['denoise']), False))
        out.append((restore_file(f, CONF_PRESETS['restore']), True))
    return out + [(deband_file(f.bits, CONF_PRESETS['deband']), True)]


def scaling_shaders(f, api='', group=''):
    """A format's scaling shaders, in stage order, Double's in the layout for `api`; Downscale's only for the
    transfers its file is made for (`group` '': SDR_DOWNSCALE, PQ or HLG; OTHER_TRANSFERS: none)."""
    return [double_file(f, api=api)] * f.doubles + [UPSCALE_FILE] + [downscale_file(f.signal)] * (group == '')


def transfer_groups(f):
    """The transfer groups a format's profiles are told apart by: SDR has the BT.1886 group ('') and the
    other SDR transfers (OTHER_TRANSFERS); PQ and HLG one each."""
    return ('', OTHER_TRANSFERS) if f.signal == 'sdr' else ('',)


def transfer_condition(f, group):
    """The Lua condition of a transfer group ('' for PQ and HLG: signal_condition tells them)."""
    if f.signal != 'sdr':
        return ''
    g = _p('gamma')
    ours = ' or '.join(f'{g} == "{t}"' for t in SDR_DOWNSCALE)
    return f' and ({ours})' if group == '' else f' and not ({ours})'


def scaling_profile(f, api, group=''):
    return f'{f.name}-scaling{"-" + api if api else ""}{"-" + group if group else ""}'


def chroma_shader(f, siting, api):
    return chroma_file(siting, (f.width, f.height) if f.doubles else None, chroma.layout(api))


OUTPUT = 'luxacris-output'          # the profile of the shaders on the finished picture, off as shipped


def _append(name, on=True):
    return f'{"" if on else "#"}glsl-shaders-append=~~/{SHADERS}/{name}'


def profiles():
    """[(name, condition or None, [lines])]: per format a plain profile of its plane shaders and one of its
    scaling shaders, the output profile, then auto profiles that apply these with Chroma for each
    format, siting and renderer, in the player's stage order (config.PIPELINE). The
    auto profiles exclude each other and select the files for the GPU API for Chroma and, where it
    runs, Double. mpv restores what an auto profile set (profile-restore=copy, which also covers what its
    nested profiles set) when its condition stops holding, and applies the next one: a video of another
    format, in the playlist or mid-file, gets its own (tests/test_shader_pack_mpv.py)."""
    out = []
    for f in FORMATS:
        what = f'{f.width}x{f.height}' if f.width else 'other sizes'
        out.append((f.name, None, [f'profile-desc=Lux Acris plane shaders for {what}, {f.bits}-bit {f.signal.upper()}',
                                   *(_append(name, on) for name, on in plane_shaders(f))]))
        for api in API_SUFFIXES if f.doubles else ('',):
            on = {'': '', 'vulkan': ' on Vulkan'}[api] if f.doubles else ''
            for group in transfer_groups(f):
                which = ", transfers other than BT.1886 (Downscale: mpv's own scaler)" if group else ''
                out.append((scaling_profile(f, api, group), None,
                            [f'profile-desc=Lux Acris scaling for {what}, {f.bits}-bit {f.signal.upper()}{on}{which}',
                             *map(_append, scaling_shaders(f, api, group))]))
    out.append((OUTPUT, None, ['profile-desc=Lux Acris shaders on the finished picture (remove the # to use them)',
                               _append(sharpen_file(SHARPEN_DEFAULT, 'sdr'), False),
                               _append(dither_file(DITHER_DEFAULT), False), '#dither=no',
                               f'#dither-depth={DITHER_DEFAULT}']))
    for f in FORMATS:
        for siting in SITINGS:
            for api in (*API_SUFFIXES, 'opengl') if f.doubles else API_SUFFIXES:
                for group in transfer_groups(f):
                    cond = f'{format_condition(f)} and ({siting_condition(siting)}) and {api_condition(api, f.doubles)}'
                    cond += transfer_condition(f, group)
                    out.append((auto_profile(f, siting, api, group), cond,
                                ['profile-restore=copy', f'profile={f.name}', _append(chroma_shader(f, siting, api)),
                                 f'profile={scaling_profile(f, doubler.layout(api) if f.doubles else "", group)}',
                                 f'profile={OUTPUT}']))
    return out


def auto_profile(f, siting, api='', group=''):
    return f'{f.name}-{siting}{"-" + api if api else ""}{"-" + group if group else ""}'


def expanded(name, table=None):
    """The option lines a profile sets, its nested profiles' in their place (what mpv applies)."""
    table = table or {n: lines for n, _, lines in profiles()}
    out = []
    for line in table[name]:
        out += expanded(line.removeprefix('profile='), table) if line.startswith('profile=') else [line]
    return out


CONF_HEAD = '''# {spdx}
# {copyright}
#
# Lux Acris shader pack {version}: a sample mpv.conf. Copy the pack's shaders folder into mpv's config
# folder (beside mpv.conf) and add these lines to mpv.conf; the README says more.
#
# For each video, one of the auto profiles at the end picks the shaders made for its size, bit depth,
# transfer, chroma siting and GPU API. This covers 4:2:0 video at 8 and 10 bits. Other video plays without them.
# To change a choice, edit the plain profile of the format ([luxacris-<size>-<bits>bit-<signal>]):
#   - Restore for compressed or streamed video: -detail.glsl -> -compressed.glsl
#   - Deband for compressed or streamed video: -quality.glsl -> -compressed.glsl
#     (Deband acts on exactly the sizes in its files' Made-For line; mpv's own deband stays as you set
#     it, off unless you turned it on, and with it on both run on those sizes)
#   - Denoise: remove the # before its line (-medium keeps grain, -strong removes it)
# Double, Upscale and Downscale are in [luxacris-<size>-<bits>bit-<signal>-scaling]; remove a line
# to leave that step to mpv. Downscale's SDR file is made for BT.1886: SDR video with another transfer
# (sRGB, a gamma, a camera log curve) gets the profiles ending in -other-transfers, without Downscale,
# and shrinks with mpv's own scaler. Vulkan uses the -vulkan files for Chroma and Double.
# OpenGL uses the -vulkan file for Chroma only. Direct3D 11 uses the files without that suffix.
# Sharpen and Dither are off for every video in [{output}]. Remove
# the # before their lines. Sharpen as written is for an SDR output (-pq.glsl for SDR video on an
# HDR output, -pq-hdr.glsl for HDR video there); Dither for an 8-bit display (dither-10bit.glsl
# with dither-depth=10 for a 10-bit one).

[default]
vo=gpu-next
'''


def conf_text(version):
    out = [CONF_HEAD.format(spdx=f'{SPDX_TAG} CC-BY-4.0', copyright=COPYRIGHT, version=version, output=OUTPUT)]
    for name, cond, lines in profiles():
        out.append(f'\n[{name}]\n' + (f'profile-cond={cond}\n' if cond else '') + ''.join(f'{x}\n' for x in lines))
    return ''.join(out)


# ---------------------------------------------------------------- the pack

def version():
    return tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']


def offer_text(version):
    text = SOURCE_OFFER.read_text(encoding='utf-8').replace('$version', version)
    if '$' in text:
        raise SystemExit(f'{SOURCE_OFFER.name}: a field is left: {text[text.index("$"):][:30]!r}')
    return text


def build(out, version, package=True):
    """Write the pack's folder (out/NAME-version) and, with `package`, its zip and checksum; return
    (folder, zip or None)."""
    dist = Path(out) / f'{NAME}-{version}'
    if dist.exists():
        shutil.rmtree(dist)
    (dist / SHADERS).mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix='luxacris-pack-') as work:
        for s in shaders():
            text = pack_text(s.generate(work), s.title)
            read_header(text)           # one of each field (a repeated field stops the build)
            (dist / SHADERS / s.name).write_text(text, encoding='utf-8', newline='\n')
    (dist / CONF).write_text(conf_text(version), encoding='utf-8', newline='\n')
    # text files with LF line endings, whatever the checkout's
    (dist / 'README.md').write_text(README.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    (dist / 'LuxAcris-SOURCE-OFFER.txt').write_text(offer_text(version), encoding='utf-8', newline='\n')
    for name, source in LICENCE_FILES.items():
        (dist / name).parent.mkdir(parents=True, exist_ok=True)
        (dist / name).write_text((ROOT / source).read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    if not package:
        return dist, None
    z = Path(out) / f'{dist.name}.zip'
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(p for p in dist.rglob('*') if p.is_file()):
            info = zipfile.ZipInfo(f'{dist.name}/{path.relative_to(dist).as_posix()}', FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    sha = hashlib.sha256(z.read_bytes()).hexdigest()
    z.with_suffix('.zip.sha256').write_text(f'{sha}  {z.name}\n', encoding='ascii', newline='\n')
    return dist, z


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', type=Path, default=ROOT / 'dist' / 'shader-pack')
    ap.add_argument('--version', default=None, help="the release's version (default: pyproject.toml's)")
    ap.add_argument('--no-zip', action='store_true')
    a = ap.parse_args(argv)
    dist, z = build(a.out, a.version or version(), package=not a.no_zip)
    files = sorted((dist / SHADERS).iterdir())
    print(f'{dist}: {len(files)} shaders, {sum(p.stat().st_size for p in files) / 1024 ** 2:.1f} MiB')
    if z:
        print(f'{z}: {z.stat().st_size / 1024 ** 2:.1f} MiB, SHA-256 {z.with_suffix(".zip.sha256").read_text().split()[0]}')


if __name__ == '__main__':
    main()
