# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Each plugin's shader generator and how its GPU passes are recognised, in one place.

Used by the test pack (`luxacris.test_pack`) and the golden-frame tests (`tests/golden_frames.py`),
which make the plugins' shaders outside the player, and by the player for its pass names.
`REGISTRY` is the one place that names each plugin's generator module and the key of its pass-name
pattern in `SHADER_NAMES` (the patterns the player recognises its passes by): a renamed module
changes its row here and nothing else. The routine tests (`tests/test_plugin_shaders.py`) call every
generator the test pack and the golden-frame tests use and check its pass names against the
pattern, so a rename that misses this file fails there instead of in the GPU tier.
"""
from dataclasses import dataclass
import importlib
import re

# How libplacebo's errors and vo-passes name each kind's shaders: pass descriptions (//!DESC) and
# texture names (//!SAVE, //!TEXTURE). A texture name is matched as a prefix: libplacebo's compile
# log shows it as NAME_raw, NAME_pos, ... The keys are app.STAGE_KINDS' values.
SHADER_NAMES = {"denoise": re.compile(r"luxacris[ _-]denoise|[\\/]denoise-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl|\bLUXACRIS_DNZ_", re.I),
                "pmp": re.compile(r"\bpmp[ _-]", re.I), "rca": re.compile(r"\brca[ _-]", re.I),
                "chroma": re.compile(r"(?i:luxacris[ _-]chroma)|[\\/]chroma-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl|\bLUXACRIS_C\d"),
                "double": re.compile(r"\bDBL[ _]"),
                "downscale": re.compile(r"luxacris[ _-]downscale|[\\/]downscale-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl|\bluxacris_x\d", re.I),
                "upscale": re.compile(r"(?i:luxacris[ _-]upscale)|[\\/]upscale-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl|\bUPSCALE_X\d"),
                "motion": re.compile(r"(?i:luxacris[ _-]motion)|[\\/]motion-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl|\bMOTION_X\d"),
                "sharpen": re.compile(r"luxacris[ _-]sharpen|[\\/]sharpen-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl", re.I), "dither": re.compile(r"luxacris[ _-]dither|[\\/]dither-(?:[\w.]+-)*[0-9a-f]{12}(?:-pregrain\d*)?\.glsl", re.I),
                # Room and the levels are the player's own (luxacris.room, luxacris.levels), no plugins: named here
                # for their passes and failures
                "room": re.compile(r"luxacris[ _-]room|[\\/]room-(?:[\w.]+-)*[0-9a-f]{12}\.glsl", re.I),
                "levels": re.compile(r"luxacris[ _-]levels|[\\/]levels-(?:[\w.]+-)*[0-9a-f]{12}\.glsl", re.I)}


@dataclass(frozen=True)
class Plugin:
    label: str          # the user-facing name
    module: str         # its generator module under luxacris
    names: str          # its key in SHADER_NAMES (its pass names)


REGISTRY = {
    'denoise': Plugin('Denoise', 'denoise', 'denoise'),
    'restore': Plugin('Restore', 'rca', 'rca'),
    'deband': Plugin('Deband', 'pmp_deband', 'pmp'),
    'chroma': Plugin('Chroma', 'chroma', 'chroma'),
    'double': Plugin('Double', 'doubler', 'double'),
    'downscale': Plugin('Downscale', 'downscale', 'downscale'),
    'upscale': Plugin('Upscale', 'upscale', 'upscale'),
    'motion': Plugin('Motion', 'motion', 'motion'),
    'sharpen': Plugin('Sharpen', 'sharpen', 'sharpen'),
    'dither': Plugin('Dither', 'dither', 'dither'),
}
PLUGINS = tuple(REGISTRY)
LABELS = {name: plugin.label for name, plugin in REGISTRY.items()}


def module(plugin):
    """The plugin's generator module (REGISTRY)."""
    return importlib.import_module(f'luxacris.{REGISTRY[plugin].module}')


@dataclass(frozen=True)
class Source:
    """The video a shader is made for: size, bit depth, 4:2:0, and its transfer (`trc`: 'sdr', 'pq'
    or 'hlg', as mpv's video-params/gamma names the HDR ones)."""
    width: int
    height: int
    bits: int = 8
    trc: str = 'sdr'


def pass_pattern(plugin):
    """The regular expression that recognises the plugin's GPU pass names (vo-passes `desc`): the
    player's own, SHADER_NAMES[REGISTRY[plugin].names]."""
    return SHADER_NAMES[REGISTRY[plugin].names]


def is_pass(plugin, desc):
    return bool(pass_pattern(plugin).search(desc or ''))


def available(plugin, preset=None):
    """Whether the plugin's shader can be made in this build (Double's models ship separately)."""
    if plugin == 'double':
        return module('double').shipped(double_preset(preset)[0])
    return plugin in REGISTRY


def double_preset(preset):
    """Double's preset as (model, strength): '<model>', or 'streamed:<strength>' for Double Stream at a Restore
    preset's strength (doubler.SIGMA's keys, the strength doubler.choose gives it); strength None: the shader's
    own default."""
    model, _, strength = (preset or 'clean').partition(':')
    return model, strength or None


def shader_file(plugin, source, folder, preset=None, mma=False, api='', luma_only=False, after='', doubled=False,
                output='sdr', phase=None, denoise_small=False):
    """Make the plugin's shader for `source` (Source) in `folder` and return its path. `preset`:
    the plugin's own preset (Denoise's strength, Restore 'detail' / 'compressed', Deband 'quality' / 'compressed',
    Double's model or 'streamed:<strength>' (double_preset), Downscale's transfer (by default the source's), Sharpen's strength or '<strength>-hdr' for its
    HDR amount on a PQ output, Dither's output depth); None: the player's default.
    `mma`: Restore's and Double's matrix-core variant. `api`: the GPU API it runs on
    (Double's and Denoise's layouts and the rounding of Chroma and Upscale). `luma_only`: Restore's luma-only form (Fit to this GPU's step: the 4:2:2 layout on
    4:2:0 video). `after`: Denoise's form after the Dolby Vision enhancement layer, for that chroma siting
    (denoise.VideoFormat.after). `doubled`: Chroma's form where Double runs (Double at its default
    threshold on `source`). `output`: the output's transfer ('sdr' or 'pq'), which Sharpen's and Motion's shaders are made for.
    Chroma's siting is `preset` (chroma.SITINGS, 'left' by default). Motion's `source` is the picture
    it works on, at the output's size; its level and phase are glsl-shader-opts (motion.shader_opts).
    `phase`: Dither's pattern fixed at one orientation (dither.generate; tests), None as shipped.
    `denoise_small`: use the Denoise program that needs less shared memory for an unknown target GPU."""
    gen = module(plugin)                        # KeyError for an unknown plugin
    w, h, bits = source.width, source.height, source.bits
    hdr = source.trc != 'sdr'
    if plugin == 'denoise':
        return gen.shader_file(gen.VideoFormat(w, h, bits, (2, 2), after=after), preset or gen.DEFAULT, folder,
                               small=denoise_small, large=api == 'd3d11' and not denoise_small)
    if plugin == 'restore':
        sub = (2, 1) if luma_only else (2, 2)
        return gen.shader_file(gen.VideoFormat(w, h, bits, sub, hdr), preset or 'detail', folder, mma=mma)
    if plugin == 'deband':
        return gen.shader_file(gen.VideoFormat(w, h, bits, (2, 2)), preset or 'quality', folder)
    if plugin == 'chroma':
        from .doubler import ACTIVATE
        return gen.shader_file(preset or 'left', folder, gen.Double(w, h, ACTIVATE) if doubled else None, api=api)
    if plugin == 'double':
        model, strength = double_preset(preset)
        sigma = gen.SIGMA[strength]['hdr' if hdr else 'sdr'] if strength else None     # KeyError for another
        return gen.shader_file(gen.VideoFormat(w, h, bits, hdr), model, folder, sigma=sigma, mma=mma, api=api)
    if plugin == 'downscale':
        return gen.shader_file(preset or ('bt.1886' if source.trc == 'sdr' else source.trc), folder)
    if plugin == 'upscale':
        return gen.shader_file(folder, api=api)
    if plugin == 'motion':
        return gen.shader_file(w, h, output, folder)
    if plugin == 'sharpen':
        strength = preset or 'medium'
        if strength.endswith('-hdr'):       # '<strength>-hdr': the HDR amount, a PQ source on a PQ output
            return gen.shader_file(strength[:-len('-hdr')], 'pq', folder, hdr=True)
        return gen.shader_file(strength, output, folder)
    return gen.shader_file(int(preset or 8), folder, phase=phase)        # dither
