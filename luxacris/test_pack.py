# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The test pack: one command that checks this PC's GPU, decoders and the player's processing,
and zips the results to send back (COMPATIBILITY.md, "Test pack").

    python -m luxacris.test_pack [--out FILE.zip]
    luxacris-core.exe --test-pack [FILE.zip]          (an installed build; see COMPATIBILITY.md)

1. Diagnostics (luxacris.diagnostics): Windows, adapters and drivers, displays, mpv, Vulkan, and the
   player's own playback check.
2. Clips made here by the bundled mpv: two seconds of 1080p24 H.264, HEVC 10-bit, VP9 and tiled
   AV1 (`CLIPS`).
3. Decoding: each clip on each GPU API with each of its decoders (`DECODERS`), played to the end
   in a window that is never shown, without sound (docs/dev/testing.md). Each run reports the decoder
   mpv really used, dropped frames and whether its last frame matches software decoding on the
   same API (a wrong picture, such as a tiled AV1 frame decoded green, differs).
4. Processing: the player's plugins (Restore, Deband, Double, Downscale, Sharpen, Dither) on
   Vulkan and Direct3D 11 (`PROCESSING`), with every GPU pass's time and the dropped frames.

Nothing is installed or changed; the clips and screenshots live in a temporary folder. The zip
holds summary.txt, results.json, diagnostics.txt and the mpv logs (without libplacebo's shader
listings), with no file or folder names and no user name (diagnostics.scrub). Mismatching frames are kept as small PNGs.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import time
import zipfile

from . import diagnostics, mpv_probe, plugin_shaders
from .config import MissingOverride, executable

# name -> (mpv encoder options, frames' description)
CLIPS = {
    'h264': (['--ovc=libx264', '--ovcopts=preset=veryfast,crf=20'], 'H.264 8-bit 4:2:0'),
    'hevc10': (['--ovc=libx265', '--ovcopts=preset=ultrafast,crf=22', '--vf=format=yuv420p10'], 'HEVC 10-bit 4:2:0'),
    'vp9': (['--ovc=libvpx-vp9', '--ovcopts=deadline=realtime,cpu-used=8,b=4M'], 'VP9 8-bit 4:2:0'),
    # two tile columns: Vulkan Video decoded tiled AV1 wrong (green) on the RX 9070 XT (design 11.10)
    'av1': (['--ovc=libsvtav1', '--ovcopts=preset=12,crf=35,svtav1-params=tile-columns=1'], 'AV1 8-bit 4:2:0, 2 tiles'),
}
SOURCE = 'av://lavfi:testsrc2=size=1920x1080:rate=24:duration=2'
WINDOW = (1920, 1080)
# The decoders tried on each API ('no': software, the reference each frame is compared with).
DECODERS = {'vulkan': ('vulkan', 'd3d11va-copy', 'no'), 'd3d11': ('d3d11va', 'no'), 'opengl': ('auto-safe', 'no')}
# Processing runs: (name, window size, plugins) on 1080p H.264, software decoding.
PROCESSING = (('upscale to 4K', (3840, 2160), ('restore', 'deband', 'double', 'sharpen', 'dither')),
              ('downscale to 720p', (1280, 720), ('restore', 'deband', 'downscale', 'sharpen', 'dither')))
LABELS = plugin_shaders.LABELS
# A last frame "matches" software decoding when its mean difference (8-bit RGB, at 480x270) is at
# most this. Measured on the RX 9070 XT: all 20 working
# hardware decodings differed from software by 0.00; Vulkan Video's tiled AV1 (green) by 115.7.
MATCH_MEAN = 2.0
BELOW_NORMAL = 0x00004000
# Processing runs compile every shader first (no shader cache): on Direct3D 11 the 4K run took
# 100 s on the RX 9070 XT before its first frame, so they get this long.
PROCESSING_TIMEOUT = 300
# libplacebo's debug listing of each shader's source: dropped from the logs in the zip (size).
SHADER_LISTING = re.compile(r'^\[ *[\d.]+\]\[d\]\[vo/gpu-next/libplacebo\] \[ *\d+\] ')


def make_clip(mpv, name, folder):
    """Encode SOURCE as clip `name` (CLIPS) in `folder`: (path, '') or (None, error)."""
    options, _ = CLIPS[name]
    path = Path(folder) / f'{name}.mkv'
    result = diagnostics.capture([mpv, '--no-config', '--really-quiet', SOURCE, f'--o={path}', *options,
                                  '--of=matroska'], 300)
    if result['ok'] and path.is_file() and path.stat().st_size:
        return path, ''
    return None, result['output'] or 'mpv could not encode it'


def picture(path, size=(480, 270)):
    """The PNG's pixels as RGB bytes at `size` (smoothly scaled), or None."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format.Format_RGB888).scaled(
        *size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    row = size[0] * 3
    bits = image.constBits()
    data = bytes(bits) if not hasattr(bits, 'tobytes') else bits.tobytes()
    stride = image.bytesPerLine()
    return b''.join(data[y * stride:y * stride + row] for y in range(size[1]))


def mean_difference(a, b):
    """Mean absolute difference of two equal-length byte strings (None when either is missing)."""
    if a is None or b is None or len(a) != len(b) or not a:
        return None
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def decode_run(mpv, api, decoder, clip, folder, logs):
    tag = f'{api}-{clip.stem}-{decoder}'
    shot = Path(folder) / f'{tag}.png'
    log = Path(logs) / f'{tag}.log'
    result = mpv_probe.run(mpv, clip, ['--vo=gpu-next', f'--gpu-api={api}', f'--hwdec={decoder}', '--ytdl=no'],
                           size=WINDOW, paused=False, play=10, timeout=40, shot=shot, log_file=log)
    return {'api': api, 'clip': clip.stem, 'decoder_asked': decoder, 'decoder': result.get('hwdec-current') or '',
            'context': result.get('current-gpu-context') or '', 'reason': result.get('reason'),
            'error': result.get('failed'), 'exit': result.get('exit'), 'frames': diagnostics.frames(result),
            'played_seconds': round(result.get('time-pos') or 0, 2), 'first_frame_seconds': first_frame(result),
            'shot': str(shot) if shot.is_file() else '',
            'passes_ms': round(sum(r[3] for r in mpv_probe.pass_times(result.get('vo-passes')) if r[0] == 'fresh'), 3)}


def shaders(names, folder, api=''):
    """The plugins' shader files (luxacris.plugin_shaders, the player's default presets) for a
    1920x1080 8-bit 4:2:0 SDR source, in the player's order (config.PIPELINE): the same files at every
    output size (the plugins' files follow the source, not the window). A plugin this build does not
    ship (Double's models) is left out and reported as not run."""
    source = plugin_shaders.Source(1920, 1080, 8)
    return [plugin_shaders.shader_file(name, source, folder, api=api) for name in names if plugin_shaders.available(name)]


def processing_run(mpv, api, label, size, names, clip, folder, logs):
    files = shaders(names, folder, api)
    log = Path(logs) / f'{api}-processing-{size[0]}x{size[1]}.log'
    sep = ';' if os.name == 'nt' else ':'
    result = mpv_probe.run(mpv, clip, ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--ytdl=no',
                                       '--dither=no', '--dither-depth=8',
                                       f"--glsl-shaders={sep.join(str(f) for f in files)}"],
                           size=size, paused=False, play=10, timeout=PROCESSING_TIMEOUT, log_file=log)
    times = mpv_probe.pass_times(result.get('vo-passes'))
    plugins = {}
    for name in names:
        # a plugin ran when its passes ran in a fresh render or in a redraw from the frame cache (where a
        # held last frame's output hooks run); its times are the fresh render's when it has them
        ran = [r for r in times if plugin_shaders.is_pass(name, r[1])]
        rows = [r for r in ran if r[0] == 'fresh'] or ran
        plugins[LABELS[name]] = {'ran': bool(rows), 'avg_ms': round(sum(r[3] for r in rows), 3),
                                 'peak_ms': round(sum(r[4] for r in rows), 3), 'passes': len(rows)}
    return {'api': api, 'run': label, 'window': f'{size[0]}×{size[1]}', 'context': result.get('current-gpu-context') or '',
            'reason': result.get('reason'), 'error': result.get('failed'), 'exit': result.get('exit'),
            'frames': diagnostics.frames(result),
            'played_seconds': round(result.get('time-pos') or 0, 2), 'first_frame_seconds': first_frame(result),
            'plugins': plugins,
            'total_ms': round(sum(r[3] for r in times if r[0] == 'fresh'), 3)}


def first_frame(result):
    seconds = result.get('first-frame')
    return round(seconds, 1) if isinstance(seconds, (int, float)) else None


def stopped(r):
    """' · stopped: <reason>' when a run did not play to its end, else ''."""
    if r.get('reason') in ('end', 'played'):
        return ''
    return f" · stopped: {r.get('reason')}" + (f" ({r['error']})" if r.get('error') else '')


def log_text(path):
    """An mpv log for the zip: without libplacebo's shader listings, scrubbed (diagnostics.scrub)."""
    lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    return diagnostics.scrub('\n'.join(line for line in lines if not SHADER_LISTING.match(line)) + '\n')


def summary(results):
    lines = ['Test pack', time.strftime('Made %Y-%m-%d %H:%M:%S'), '',
             'Decoding (two seconds of 1080p24 in a hidden window; "matches" = last frame equals software decoding)']
    for r in results['decoding']:
        drops = r['frames']
        match = r.get('match')
        verdict = ('reference' if r['decoder_asked'] == 'no' else
                   'no reference frame (software decoding showed none)' if r.get('no_reference') else
                   'no frame' if match is None else
                   f"matches (mean difference {r['difference']:.2f})" if match else
                   f"DIFFERS (mean difference {r['difference']:.1f})")
        lines.append(f"  {r['api']:<6} {r['clip']:<6} asked {r['decoder_asked']:<12} got {r['decoder'] or '?':<14} "
                     f"dropped {drops['dropped by the renderer']}/{drops['dropped by the decoder']} · "
                     f"{r['played_seconds']} s · GPU {r['passes_ms']} ms/frame · {verdict}{stopped(r)}")
    for clip, error in results.get('clip_errors', {}).items():
        lines.append(f'  {clip}: could not be made: {error}')
    lines += ['', 'Processing (1080p H.264, software decoding; GPU time per frame; the first frame waits for '
              'the shaders to compile)']
    for r in results['processing']:
        first = r.get('first_frame_seconds')
        lines.append(f"  {r['api']:<6} {r['run']} ({r['window']}): {r['total_ms']} ms/frame in all · dropped "
                     f"{r['frames']['dropped by the renderer']} · {r['played_seconds']} s played · first frame "
                     f"after {'?' if first is None else first} s{stopped(r)}")
        for name, p in r['plugins'].items():
            lines.append(f"      {name:<10} " + (f"{p['avg_ms']} ms avg · {p['peak_ms']} ms peak · {p['passes']} passes"
                                                if p['ran'] else 'did not run'))
    return '\n'.join(lines) + '\n'


def run(out, quick=False, progress=print):
    """Make the pack at `out` (a .zip). quick (a smoke test, the real-GPU tier's): H.264 decoded on
    Direct3D 11, the 720p processing run on Vulkan, no playback check in the diagnostics."""
    try:
        mpv = executable('mpv')
    except MissingOverride as exc:
        raise SystemExit(str(exc)) from None
    if not mpv:
        raise SystemExit('mpv not found')
    started = time.monotonic()
    results = {'made': time.strftime('%Y-%m-%d %H:%M:%S'), 'python': platform.python_version(),
               'decoding': [], 'processing': [], 'clip_errors': {}}
    with tempfile.TemporaryDirectory(prefix='luxacris-test-pack-') as folder:
        folder = Path(folder)
        logs = folder / 'logs'
        logs.mkdir()
        progress('Diagnostics…')
        info = diagnostics.report(check=not quick)
        results['diagnostics'] = info
        clips = {}
        from .vulkan_loader import problem
        blocked = problem(mpv)          # a Vulkan loader that would stop every mpv: none is started, each says why
        for name in (('h264',) if quick else CLIPS):
            if blocked:
                results['clip_errors'][name] = blocked
                continue
            progress(f'Making the {CLIPS[name][1]} clip…')
            clips[name], error = make_clip(mpv, name, folder)
            if error:
                results['clip_errors'][name] = error
        for api, decoders in (({'d3d11': ('d3d11va', 'no')} if quick else DECODERS).items()):
            for name, clip in clips.items():
                if clip is None:
                    continue
                runs = []
                for decoder in decoders:
                    progress(f'Decoding {name} on {api} with {decoder}…')
                    runs.append(decode_run(mpv, api, decoder, clip, folder, logs))
                reference = picture(runs[-1]['shot']) if runs[-1]['shot'] else None
                runs[-1].update(difference=None, match=None)         # software decoding: the reference
                for r in runs[:-1]:
                    shot = picture(r['shot']) if r['shot'] else None
                    r['no_reference'] = reference is None and shot is not None    # the missing frame is the reference's
                    r['difference'] = mean_difference(shot, reference)
                    r['match'] = None if r['difference'] is None else r['difference'] <= MATCH_MEAN
                    if r['match'] is False:
                        keep = folder / 'frames' / Path(r['shot']).name
                        keep.parent.mkdir(exist_ok=True)
                        from PySide6.QtGui import QImage
                        QImage(r['shot']).scaledToWidth(640).save(str(keep))
                results['decoding'] += runs
        if clips.get('h264') is not None:
            for api in (('vulkan',) if quick else ('vulkan', 'd3d11')):
                for label, size, names in (PROCESSING[1:] if quick else PROCESSING):
                    progress(f'Processing on {api}: {label}…')
                    results['processing'].append(processing_run(mpv, api, label, size, names, clips['h264'],
                                                                folder / 'shaders', logs))
        for r in results['decoding']:
            r.pop('shot', None)
        results['seconds'] = round(time.monotonic() - started, 1)
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as pack:
            pack.writestr('summary.txt', diagnostics.scrub(summary(results)))
            pack.writestr('diagnostics.txt', diagnostics.text(info))
            pack.writestr('results.json', diagnostics.scrub(json.dumps(results, indent=2, ensure_ascii=False)))
            for log in sorted(logs.glob('*.log')):
                pack.writestr(f'logs/{log.name}', log_text(log))
            for frame in sorted((folder / 'frames').glob('*.png')):
                pack.write(frame, f'frames/{frame.name}')
    progress(f'Saved {out}')
    return results


def default_path():
    try:
        from PySide6.QtCore import QStandardPaths
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    except ImportError:
        folder = ''
    return Path(folder or Path.home()) / time.strftime('Player test pack %Y-%m-%d %H%M.zip')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m luxacris.test_pack', description=__doc__.splitlines()[0])
    parser.add_argument('out', nargs='?', help='the zip to write (default: Documents)')
    parser.add_argument('--out', dest='out_option', help=argparse.SUPPRESS)
    parser.add_argument('--quick', action='store_true',
                        help='a smoke test: H.264 decoded on Direct3D 11, one processing run on Vulkan')
    args = parser.parse_args(argv)
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
        except (AttributeError, OSError):
            pass
    out = args.out_option or args.out or default_path()
    quiet = getattr(sys, 'frozen', False) and sys.stdout is None       # the GUI-subsystem core has no console
    run(out, quick=args.quick, progress=(lambda text: None) if quiet else (lambda text: print(text, flush=True)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
