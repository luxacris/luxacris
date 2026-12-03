# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which GPU API mpv renders with, and saying so when it is not the one asked for.

The player renders with Vulkan by default (mpv vo=gpu-next, libplacebo). On an RX
9070 XT a 4K HDR frame renders in 0.5 ms there against 1.8 ms on Direct3D 11,
2.6 ms against 5.2 ms with the artifact remover (render-only, 120 fps), and
shaders compile in about a second instead of FXC's 10-30 s. LUXACRIS_GPU_API
overrides the choice:

  (unset)  Vulkan; on a PC where Vulkan cannot start, Direct3D 11, and the
           player says so (fallback_reason)
  vulkan   Vulkan only: if it cannot start, mpv has no video output and says so
  d3d11    Direct3D 11 (the fallback API)
  opengl   OpenGL
  auto     mpv's own pick (Direct3D 11 on Windows)

The fallback is mpv's ordered GPU-context list (`--gpu-context=winvk,d3d11`,
tried in that order; verified with mpv 0.41 and Vulkan drivers disabled through
VK_LOADER_DRIVERS_DISABLE). What actually runs is mpv's current-gpu-context;
the I overlay, the Advanced stats, the Playback log and `python -m
luxacris.diagnostics` show it, and a fallback names its reason. mpv logs why
Vulkan failed only at verbose level, so the reason comes from a small Vulkan
probe (vulkan_problem) run once, only after a fallback happened.

Hardware decoding on Vulkan is Vulkan Video, zero-copy on the rendering device
(`--hwdec=vulkan,auto-safe`); a codec or GPU it cannot decode goes to mpv's
auto-safe (d3d11va-copy there), and so does the Direct3D 11 fallback (d3d11va).
The I overlay and the stats tooltip name the decoder in use (decoder_text).
Measured on an RX 9070 XT, 4K HEVC 10-bit HDR at 120 fps: d3d11va-copy, which
copies every frame back through system memory, took 95-133% of a core and
dropped 1-151 frames per 10 s; Vulkan Video takes about a third of that and
drops none, like Direct3D 11's zero-copy d3d11va. Its frames match d3d11va's
within half a code. mpv hands the shader hooks Vulkan Video's frames at the coded
size (H.264 1080p: 1920x1088 in LUMA/CHROMA); RCA and PMP process just the
picture there (luxacris.hook_gate). Other APIs keep auto-safe. LUXACRIS_HWDEC
overrides the decoder list.

A zero-copy decoder bound to the other API cannot hand mpv its frames: under
Vulkan, LUXACRIS_HWDEC=d3d11va made mpv decode 4K HEVC in software (670-695% of a
core, measured). Such a decoder is asked for as its copy-back
variant (d3d11va -> d3d11va-copy under Vulkan, vulkan -> vulkan-copy under
Direct3D 11), and the renderer line says so (decoder_note).

mpv's auto-safe never picks Vulkan Video (it is not on mpv's safe list), so the
default names it first. A video Vulkan Video cannot decode (on the RX 9070 XT:
HEVC 4:2:2 and 4:4:4, MPEG-2; on other GPUs also VP9) goes down the list,
and the renderer line names the codec it could not decode (vulkan_video_missing).

A codec Vulkan Video has a decoder for but decodes wrongly stays off
(VULKAN_VIDEO_OFF): mpv_scripts/hwdec_guard.lua takes vulkan and vulkan-copy
out of the file-local hwdec list before the decoder opens (mpv's on_preloaded,
from the track about to be selected), the rest of the list
decodes, and the renderer line says why. AV1: on the RX 9070 XT (the stock mpv and the
player's build alike) a frame of more than one
tile is decoded wrong, at most the start of the first tile right and the rest a
green picture, with vulkan and vulkan-copy alike. YouTube's AV1 is tiled at
every size (32 tiles at 4K), so the YouTube player showed green with sound.
Single-tile AV1 decodes correctly, so a check with it passes.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import NamedTuple

from .gpu_context import CONTEXTS, context_api   # mpv's GPU contexts by API (the shader layer's)

__all__ = ['APIS', 'DEFAULT', 'NAMES', 'Request', 'VULKAN_VIDEO_OFF', 'arguments', 'context_api', 'decoder_note',
           'decoder_text', 'fallback_reason', 'guard_arguments', 'hwdec_for_context', 'hwdec_option',
           'vulkan_video_missing',
           'label', 'probe_vulkan', 'renderer_line', 'request', 'vulkan_problem']

APIS = ('vulkan', 'd3d11', 'opengl', 'auto')
DEFAULT = 'vulkan'
NAMES = {'vulkan': 'Vulkan', 'd3d11': 'Direct3D 11', 'opengl': 'OpenGL'}
# The default on Windows: Vulkan, then Direct3D 11 (mpv tries the list in order).
FALLBACK_CONTEXTS = 'winvk,d3d11'
HWDEC = 'auto-safe'                 # Direct3D 11, OpenGL and mpv's own pick
VULKAN_HWDEC = 'vulkan,auto-safe'   # Vulkan (the default): Vulkan Video, else auto-safe
HWDECS = {'auto-safe', 'auto-copy-safe', 'no', 'd3d11va', 'd3d11va-copy', 'vulkan',
          'vulkan-copy', 'nvdec', 'nvdec-copy', 'videotoolbox', 'videotoolbox-copy', 'vaapi', 'vaapi-copy'}
# Zero-copy decoders that only one GPU API can display (mpv's hwdec interop).
INTEROP = {'d3d11va': 'd3d11', 'vulkan': 'vulkan'}
# Zero-copy decoders (any other copies every frame back through system memory).
ZERO_COPY = {'d3d11va', 'vulkan', 'nvdec', 'vaapi', 'videotoolbox', 'dxva2', 'cuda'}


class Request(NamedTuple):
    api: str          # APIS
    explicit: bool    # set through LUXACRIS_GPU_API (no fallback for an explicit API)

    @property
    def fallback(self):
        """The default on Windows: Direct3D 11 if Vulkan cannot start."""
        return not self.explicit and self.api == 'vulkan' and os.name == 'nt'


# mpv's video output.
VIDEO_OUTPUT = 'gpu-next'


def renewed_output(n):
    """The `vo` value of the n-th renewal (DisplayIntegration.renew_output): the same output under a
    label never used before. mpv makes its video output again only when the option's value changes (set
    to the value it has, it does nothing), and an mpv the backend restarted runs its first --vo again."""
    return f'@luxacris-renewed-{n}:{VIDEO_OUTPUT}'


def request(environ=None) -> Request:
    environ = os.environ if environ is None else environ
    value = (environ.get('LUXACRIS_GPU_API') or '').strip().lower()
    if value and value not in APIS:
        raise ValueError('LUXACRIS_GPU_API must be vulkan, d3d11, opengl, or auto (unset: Vulkan, '
                         'Direct3D 11 if Vulkan cannot start).')
    return Request(value or DEFAULT, bool(value))


def arguments(environ=None) -> list[str]:
    """mpv's renderer options: vo, GPU API (or the fallback context list), the Direct3D 11 adapter where
    there are several (adapter_arguments) and hwdec."""
    environ = os.environ if environ is None else environ
    wanted = request(environ)
    hwdec = hwdec_option(environ, wanted.api)
    api = f'--gpu-context={FALLBACK_CONTEXTS}' if wanted.fallback else f'--gpu-api={wanted.api}'
    return [f'--vo={VIDEO_OUTPUT}', api, *adapter_arguments(), *guard_arguments(hwdec), f'--hwdec={hwdec}']


def adapter_arguments(adapters=None) -> list[str]:
    """['--d3d11-adapter=<name>'] where DXGI lists several hardware adapters: mpv renders with Direct3D
    11 (chosen, or standing in for Vulkan) on the one the player names and keys Fit to this GPU's
    measurements by (quality_tiers.d3d11_adapter, design 11.20), not on its own default, which a per-app
    GPU preference for mpv's executable could change. [] with one adapter (mpv's default is it), or
    when the name would be ambiguous. Vulkan ignores the option."""
    from . import quality_tiers
    name = quality_tiers.d3d11_adapter(adapters)
    return [f'--d3d11-adapter={name}'] if name else []


def guard_arguments(hwdec) -> list[str]:
    """mpv options that keep Vulkan Video off for the codecs in VULKAN_VIDEO_OFF
    (mpv_scripts/hwdec_guard.lua) when the `hwdec` list names Vulkan Video; []
    otherwise. The player changes hwdec at runtime only to vulkan-copy
    (interlaced video) or for the Direct3D 11 fallback, in both cases with this
    list started, so the script is already loaded."""
    if not VULKAN_VIDEO_OFF or not set(str(hwdec or '').split(',')) & VULKAN_VIDEO:
        return []
    return [f'--script={GUARD_SCRIPT}', f"--script-opts-append=luxacris_hwdec-off={'+'.join(sorted(VULKAN_VIDEO_OFF))}"]


def _decoders(environ, api):
    """(mpv's hwdec list for `api`, [(asked, sent)] for each decoder swapped for its copy-back variant)."""
    hwdec = (environ.get('LUXACRIS_HWDEC') or '').strip() or (VULKAN_HWDEC if api == 'vulkan' else HWDEC)
    parts = hwdec.split(',')
    if not all(part in HWDECS for part in parts):
        raise ValueError('Unsupported LUXACRIS_HWDEC value. Use auto-safe, auto-copy-safe, no, or a documented '
                         'decoder (a comma-separated list is tried in order).')
    swapped = [(part, f'{part}-copy') for part in parts
               if api in ('vulkan', 'd3d11') and INTEROP.get(part, api) != api]
    copies = dict(swapped)
    return [copies.get(part, part) for part in parts], swapped


def hwdec_option(environ=None, api=None) -> str:
    """mpv's hwdec value for `api` (default: the API asked for): 'vulkan,auto-safe'
    by default on Vulkan."""
    environ = os.environ if environ is None else environ
    return ','.join(_decoders(environ, api or request(environ).api)[0])


def hwdec_for_context(context, environ=None) -> str:
    """The hwdec value to set once mpv started another API than the one asked for
    (Direct3D 11 standing in for Vulkan), '' when nothing changes. Only an
    LUXACRIS_HWDEC list needs it: the default's Vulkan Video simply fails on Direct3D
    11 and auto-safe follows; but LUXACRIS_HWDEC=d3d11va was sent as d3d11va-copy
    and LUXACRIS_HWDEC=vulkan would decode in software there."""
    environ = os.environ if environ is None else environ
    api = context_api(context)
    if not (environ.get('LUXACRIS_HWDEC') or '').strip() or api is None:
        return ''
    try:
        asked, sent = hwdec_option(environ), hwdec_option(environ, api)
    except ValueError:
        return ''
    return sent if sent != asked else ''


# The codecs Vulkan Video has decoders for (FFmpeg's Vulkan hwaccels).
VULKAN_CODECS = {'h264', 'hevc', 'av1', 'vp9'}
VULKAN_VIDEO = {'vulkan', 'vulkan-copy'}
# Codecs Vulkan Video has a decoder for but decodes wrongly, kept off by
# mpv_scripts/hwdec_guard.lua with this reason in the renderer line. On every
# GPU: only the RX 9070 XT was measured, and a wrong frame would be silent.
# tests/test_gpu_api_mpv.py::test_vulkan_video_still_breaks_tiled_av1_and_the_guard_decodes_it
# fails once the bundled mpv decodes tiled AV1 correctly here; then the entry can go.
VULKAN_VIDEO_OFF = {
    'av1': 'Vulkan Video is off for AV1: it decodes tiled AV1 wrong (a green picture)',
}
GUARD_SCRIPT = Path(__file__).resolve().parent / 'mpv_scripts' / 'hwdec_guard.lua'


def vulkan_video_missing(context, hwdec, codec='', pixelformat='', environ=None, image=False) -> str:
    """Why Vulkan Video does not decode this video, when mpv renders with Vulkan,
    Vulkan Video is the first decoder asked for and another one (or software)
    decodes: 'Vulkan Video cannot decode hevc yuv422p10 on this GPU' for a codec
    it has, 'Vulkan Video has no mpeg2video decoder' for one it has not, the
    VULKAN_VIDEO_OFF reason for a codec kept off (whenever the list names Vulkan
    Video). '' for still pictures (cover art) and raw video, and otherwise."""
    environ = os.environ if environ is None else environ
    if (context_api(context) != 'vulkan' or not hwdec or hwdec in VULKAN_VIDEO or image
            or codec in ('rawvideo', '')):
        return ''
    try:
        decoders = _decoders(environ, 'vulkan')[0]
    except ValueError:
        return ''
    if codec in VULKAN_VIDEO_OFF and set(decoders) & VULKAN_VIDEO:
        return VULKAN_VIDEO_OFF[codec]
    if decoders[0] != 'vulkan':
        return ''
    if codec not in VULKAN_CODECS:
        return f'Vulkan Video has no {codec} decoder'
    what = ' '.join(part for part in (codec, pixelformat) if part)
    return f'Vulkan Video cannot decode {what} on this GPU'


def decoder_note(environ=None, api=None) -> str:
    """'LUXACRIS_HWDEC d3d11va needs Direct3D 11: d3d11va-copy instead' when a
    zero-copy decoder of the other API was swapped for its copy-back variant
    for `api` (default: the API asked for; the player passes the one mpv
    started); '' otherwise (also for an invalid setting, which arguments() reports)."""
    environ = os.environ if environ is None else environ
    try:
        swapped = _decoders(environ, api or request(environ).api)[1]
    except ValueError:
        return ''
    return '; '.join(f'LUXACRIS_HWDEC {asked} needs {NAMES[INTEROP[asked]]}: {sent} instead' for asked, sent in swapped)


def label(context) -> str:
    """'Vulkan', 'Direct3D 11', 'OpenGL', or the raw context name."""
    api = context_api(context)
    return NAMES.get(api, str(context or ''))


_probed = None


def probe_vulkan() -> tuple[str, str]:
    """(problem, summary): why Vulkan cannot render on this PC in words ('' when
    the runtime, driver and GPU are fine) and what was found ('Vulkan 1.4.335 ·
    AMD Radeon RX 9070 XT'). Probed once per process: a Vulkan instance is
    created and destroyed. A driver that throws must not take the player down."""
    global _probed
    if _probed is None:
        try:
            _probed = _probe_vulkan()
        except Exception as exc:   # noqa: BLE001
            _probed = (f'the Vulkan driver failed ({type(exc).__name__})', '')
    return _probed


def vulkan_problem() -> str:
    """Why mpv could not start Vulkan, for the fallback's reason."""
    problem, summary = probe_vulkan()
    return problem or f"mpv could not create a Vulkan window context ({summary or 'Vulkan itself works'})"


# Direct3D 11's shader compiler: libplacebo loads Windows' own first (System32) and keys every program it compiles
# into mpv's shader cache by that DLL's version (pass_cache_signature), so a Windows update that replaces it leaves
# every cached Direct3D 11 program unused (measured, 10.0.26100.9818 to 10.0.26100.9974: a cache prepared before the
# update shared 3 of its 660 objects with one prepared after)
SHADER_COMPILER = 'd3dcompiler_47.dll'


def compiler_path():
    """Windows' own d3dcompiler_47.dll, in System32: where libplacebo loads it from first (SysWOW64's copy, a
    32-bit process's, may be another version)."""
    return Path(os.environ.get('SystemRoot') or r'C:\Windows') / 'System32' / SHADER_COMPILER


def file_version(fixed) -> str:
    """'major.minor.build.revision' from a VS_FIXEDFILEINFO's 13 words: the file version (dwFileVersionMS and LS),
    as libplacebo's pl_get_dll_version reads it, not the product version after it; '' without the structure's
    signature."""
    if len(fixed) < 13 or fixed[0] != 0xFEEF04BD:
        return ''
    high, low = fixed[2], fixed[3]
    return f'{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}'


def shader_compiler(path=None) -> str:
    """The version of the shader compiler mpv's Direct3D 11 renderer compiles with: Windows' own
    d3dcompiler_47.dll (compiler_path; `path`: another file), as libplacebo reads it (file_version);
    '' where it cannot be read. Part of what each Direct3D 11 program in the shader cache depends on
    (gpu_prepare.fingerprint, shader_warmup.compiled_for)."""
    if path is None:
        path = compiler_path()
    try:
        version = ctypes.WinDLL('version')
        size_of, read, query = version.GetFileVersionInfoSizeW, version.GetFileVersionInfoW, version.VerQueryValueW
        size_of.argtypes, size_of.restype = [ctypes.c_wchar_p, ctypes.c_void_p], ctypes.c_uint32
        read.argtypes, read.restype = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p], ctypes.c_int
        query.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
                          ctypes.POINTER(ctypes.c_uint)]
        query.restype = ctypes.c_int
        size = size_of(str(path), None)
        if not size:
            return ''
        data = ctypes.create_string_buffer(size)
        info, length = ctypes.c_void_p(), ctypes.c_uint()
        if not read(str(path), 0, size, data) or not query(data, '\\', ctypes.byref(info), ctypes.byref(length)):
            return ''
        if length.value < 52:       # a VS_FIXEDFILEINFO is 13 words
            return ''
        return file_version(tuple(ctypes.cast(info, ctypes.POINTER(ctypes.c_uint32 * 13)).contents))
    except (OSError, AttributeError, ValueError):
        return ''


def _version(value):
    return f'{value >> 22 & 0x7f}.{value >> 12 & 0x3ff}.{value & 0xfff}'


# The probe's Vulkan application and engine name: the lower-case ID (luxacris/app_ids.py), as
# matrix_cores' probe ('luxacris-probe', engine 'luxacris'); a driver's per-app profile may key on it.
VULKAN_NAME = b'luxacris'


def _probe_vulkan():
    if os.name != 'nt':
        return '', 'not probed off Windows'
    from .vulkan_loader import library
    loader = library()      # the loader mpv loads: Windows' own, else the mpv build's (luxacris.vulkan_loader)
    try:
        vk = ctypes.WinDLL(loader or 'vulkan-1')
    except OSError:
        return 'no Vulkan runtime is installed (vulkan-1.dll)', ''

    class AppInfo(ctypes.Structure):
        _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p), ('pApplicationName', ctypes.c_char_p),
                    ('applicationVersion', ctypes.c_uint32), ('pEngineName', ctypes.c_char_p),
                    ('engineVersion', ctypes.c_uint32), ('apiVersion', ctypes.c_uint32)]

    class InstanceInfo(ctypes.Structure):
        _fields_ = [('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p), ('flags', ctypes.c_uint32),
                    ('pApplicationInfo', ctypes.POINTER(AppInfo)), ('enabledLayerCount', ctypes.c_uint32),
                    ('ppEnabledLayerNames', ctypes.c_void_p), ('enabledExtensionCount', ctypes.c_uint32),
                    ('ppEnabledExtensionNames', ctypes.c_void_p)]

    needed = (1 << 22) | (2 << 12)        # VK_API_VERSION_1_2, libplacebo's minimum
    app = AppInfo(0, None, VULKAN_NAME, 1, VULKAN_NAME, 1, needed)
    info = InstanceInfo(1, None, 0, ctypes.pointer(app), 0, None, 0, None)
    instance = ctypes.c_void_p()
    vk.vkCreateInstance.restype = ctypes.c_int32
    vk.vkEnumeratePhysicalDevices.restype = ctypes.c_int32
    vk.vkDestroyInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    result = vk.vkCreateInstance(ctypes.byref(info), None, ctypes.byref(instance))
    if result == -9:                                    # VK_ERROR_INCOMPATIBLE_DRIVER
        return 'no Vulkan driver for this GPU', ''
    if result != 0:
        return f'the Vulkan driver could not start (VkResult {result})', ''
    try:
        count = ctypes.c_uint32()
        if vk.vkEnumeratePhysicalDevices(instance, ctypes.byref(count), None) != 0 or not count.value:
            return 'Vulkan found no GPU', ''
        devices = (ctypes.c_void_p * count.value)()
        vk.vkEnumeratePhysicalDevices(instance, ctypes.byref(count), devices)
        found = []
        for device in devices[:count.value]:
            # VkPhysicalDeviceProperties: apiVersion, driverVersion, vendorID,
            # deviceID, deviceType, then deviceName[256].
            props = ctypes.create_string_buffer(4096)
            vk.vkGetPhysicalDeviceProperties(ctypes.c_void_p(device), props)
            version = int.from_bytes(props.raw[:4], 'little')
            name = props.raw[20:276].split(b'\0', 1)[0].decode('utf-8', 'replace')
            found.append((version, name))
        version, name = max(found)
        summary = f'Vulkan {_version(version)} · {name}'
        if version < needed:
            return f'{name} supports only Vulkan {_version(version)} (mpv needs 1.2)', summary
        return '', summary
    finally:
        vk.vkDestroyInstance(instance, None)


def fallback_reason(context, wanted: Request | None = None) -> str:
    """'Vulkan could not start: …' when mpv runs another API than the default
    Vulkan (the Direct3D 11 fallback); '' otherwise. An explicit
    LUXACRIS_GPU_API never falls back (mpv then has no video output)."""
    wanted = request() if wanted is None else wanted
    api = context_api(context)
    if api is None or api == wanted.api or wanted.api == 'auto':
        return ''
    return f'{NAMES[wanted.api]} could not start: {vulkan_problem() if wanted.api == "vulkan" else "see the log"}'


def decoder_text(hwdec) -> str:
    """mpv's hwdec-current as the overlay says it: 'vulkan (zero-copy)',
    'd3d11va-copy (copy-back)', 'software'; '' while unknown."""
    hwdec = str(hwdec or '')
    if not hwdec:
        return ''
    if hwdec == 'no':
        return 'software'
    return f"{hwdec} ({'zero-copy' if hwdec in ZERO_COPY else 'copy-back'})"


def renderer_line(context, hwdec='', reason='', note='') -> str:
    """'Renderer: Vulkan · decoder vulkan (zero-copy)', or with a fallback
    'Renderer: Direct3D 11 · Vulkan could not start: no Vulkan driver for this
    GPU · decoder d3d11va (zero-copy)'. `note`: decoder_note. '' before mpv has
    a GPU context."""
    if not context:
        return ''
    parts = [label(context)]
    if reason:
        parts.append(reason)
    decoder = decoder_text(hwdec)
    if decoder:
        parts.append(f'decoder {decoder}')
    if note:
        parts.append(note)
    return 'Renderer: ' + ' · '.join(parts)
