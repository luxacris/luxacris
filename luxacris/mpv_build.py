# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's own mpv build (installer/mpv-patches): its layout, and the marks its patches leave in its files.

MARKS: the marks a build must carry; who checks them: docs/dev/mpv-updates.md. build-mpv.sh runs
`python -m luxacris.mpv_build marks <folder>`, then `build <folder> <release>`.

The build's layout (`own_build`): mpv.exe with its DLLs beside it, one libplacebo-<API>.dll that mpv.exe
loads, SHA256SUMS listing every other file with its SHA-256, and luxacris-install.json naming the build's
release and the SHA-256 of that SHA256SUMS. A stock mpv (shinchiro's: one mpv.exe with libplacebo inside)
has neither record. Standard library only: build-mpv.sh runs it with MSYS2's Python.
"""
from collections import namedtuple
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

SUMS = 'SHA256SUMS'
RECORD = 'luxacris-install.json'
PLACEBO = re.compile(r'libplacebo-\d+\.dll', re.IGNORECASE)    # the build's libplacebo, beside mpv.exe
AVCODEC = re.compile(r'avcodec-\d+\.dll', re.IGNORECASE)       # the build's FFmpeg libavcodec, beside mpv.exe

# file: 'mpv.exe', 'libplacebo' (the build's libplacebo DLL) or 'avcodec' (its FFmpeg libavcodec DLL); text: the
# bytes the patch puts in that file; patch: its file in installer/mpv-patches; change: what it gives, for a refused
# update's status; effect: what differs without it, for the players' HDR Warning (None: an mpv.exe mark, which the
# player asks mpv about itself, display_integration; or a change that leaves HDR video looking the same).
Mark = namedtuple('Mark', 'file text patch change effect')
MARKS = (
    Mark('mpv.exe', 'sub-ass-color-space', '0001-vo_gpu_next-add-sub-ass-color-space.patch',
         "styled subtitles' colour space on an HDR output", None),
    Mark('libplacebo', 'frame_px_active', 'libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch',
         'the HDR frame average weighted by picture area',
         'with dynamic peak detection, black areas such as letterbox bars change the brightness of the picture'),
    Mark('libplacebo', "PQ target black at or below the source's",
         'libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch',
         "the video's black kept on a PQ output",
         'on an HDR output with a deep black, the tone curve also changes scenes the display could show as they are'),
    Mark('mpv.exe', 'A frame has more than %d passes: vo-passes lists', '0002-vo-list-up-to-128-passes-per-frame.patch',
         'the timings of up to 128 passes a frame', None),
    Mark('mpv.exe', 'glsl-shaders-disabled', '0003-vo_gpu_next-add-glsl-shaders-disabled.patch',
         'the list of the shaders libplacebo turned off', None),
    Mark('libplacebo', 'Hook pass names no transfer helper',
         'libplacebo-0003-shaders-custom_mpv-transfer-helpers-only-when-used.patch',
         'shaders that are not compiled again for a second output', None),
    Mark('libplacebo', 'D3D11 timer query ended before it started',
         'libplacebo-0004-d3d11-skip-timer-results-that-end-before-they-start.patch',
         'Direct3D 11 timings that end before they start', None),
    Mark('libplacebo', 'lessThanEqual(abs(el_centered)', 'libplacebo-0005-dovi-enhancement-layer-codes-as-full-range.patch',
         "the range of a Dolby Vision enhancement layer's codes",
         'Dolby Vision video with a full enhancement layer has the layer added on a slightly different scale'),
    Mark('libplacebo', 'Static peak from MaxCLL', 'libplacebo-0006-shaders-colorspace-static-peak-from-maxcll.patch',
         "MaxCLL as an HDR10 video's peak",
         'without peak detection, HDR10 video whose brightest pixel is below its mastering peak is tone mapped as '
         'if it reached that peak'),
    Mark('libplacebo', 'compact_hook_fbos', 'libplacebo-0007-renderer-hook-outputs-with-declared-components.patch',
         'shader outputs with only the channels they use', None),
    Mark('libplacebo', 'output_fbos_float32', 'libplacebo-0008-renderer-output-stages-in-32-bit-float.patch',
         'the output stages in 32-bit float', None),
    Mark('libplacebo', 'frame_signature', 'libplacebo-0009-shaders-custom_mpv-frame-signature.patch',
         "the frame's identity for shaders", None),
    Mark('libplacebo', 'peak_gpu_smoothing', 'libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch',
         'HDR peak detection kept on the GPU', None),
    Mark('libplacebo', 'Failed polling a buffer read', 'libplacebo-0011-d3d11-buffer-poll.patch',
         'Direct3D 11 buffer reads without waiting', None),
    Mark('libplacebo', 'A PERSIST pass hooks one texture', 'libplacebo-0012-shaders-custom_mpv-persist.patch',
         "a shader's own output for the frame before", None),
    Mark('mpv.exe', 'frame_resets', '0004-vo_gpu_next-frame-parameters-for-hooks.patch',
         "the frame's identity, seeks and redraws for shaders", None),
    Mark('libplacebo', 'Failed acquiring the next frame for hooks',
         'libplacebo-0013-shaders-custom_mpv-next-frame.patch', "the next frame's planes for shaders", None),
    Mark('mpv.exe', 'A shader reads the next frame', '0005-vo_gpu_next-next-frame-for-hooks.patch',
         'the next frame mapped for shaders that read it', None),
    Mark('libplacebo', 'overlays_sdr_blend', 'libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch',
         'subtitles on an HDR output blended as on an SDR one, as an option', None),
    Mark('mpv.exe', 'Screenshot target %dx%d %s, copyable', '0006-vo_gpu_next-screenshot-target-can-be-copied.patch',
         'screenshots with subtitles blended as on screen', None),
    Mark('mpv.exe', "EL packets at the BL packets' file positions",
         '0007-demux-dovi_split-el-packets-at-the-bl-positions.patch',
         'subtitles and audio tracks picked during play on Dolby Vision profile 7 videos', None),
    Mark('avcodec', 'A new D3D11VA video decoder after a flush',
         'ffmpeg-0001-h264-hwaccel-a-new-hardware-decoder-on-a-flush.patch',
         'H.264 hardware decoding without repeated pictures after a seek', None),
    Mark('libplacebo', 'Failed acquiring frame %d ahead for hooks',
         'libplacebo-0015-shaders-custom_mpv-frames-ahead.patch', 'the frames after the next one for shaders', None),
    Mark('libplacebo', 'Failed rendering frame %d ahead for the output',
         'libplacebo-0016-renderer-frames-ahead-at-the-output-stage.patch',
         'the frames ahead at the output stage for shaders', None),
    Mark('mpv.exe', 'A shader reads %d frames ahead', '0008-vo_gpu_next-frames-ahead-for-hooks.patch',
         'the frames ahead mapped for shaders that read them', None),
    Mark('avcodec', 'palette_colorspace', 'ffmpeg-0002-pgssubdec-palettes-with-the-video-s-matrix.patch',
         "Blu-ray image subtitles' palettes converted with the video's colour matrix", None),
    Mark('mpv.exe', 'converts PGS palettes by their height only', '0009-sd_lavc-pgs-palettes-with-the-video-s-matrix.patch',
         "the video's colour matrix given to the Blu-ray subtitle decoder", None),
    Mark('mpv.exe', 'image-subs-scale-antiring', '0010-vo_gpu_next-image-subs-scale.patch',
         'image subtitles enlarged with a chosen scaler', None),
    Mark('libplacebo', 'CONVERTED', 'libplacebo-0017-renderer-converted-hook-stage.patch',
         'sharpening once per film frame rather than at every refresh', None),
    Mark('libplacebo', 'LUMA_PREGRAIN', 'libplacebo-0018-renderer-hook-stages-before-film-grain.patch',
         "the film's grain added after Denoise, Restore and Deband", None),
    Mark('libplacebo', 'DOVI_COMPOSED', 'libplacebo-0019-renderer-dovi-composed-hook-stage.patch',
         'Restore and Deband with a Dolby Vision full enhancement layer', None),
    Mark('libplacebo', "The swapchain's images cannot be copied",
         'libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch',
         'subtitles on an HDR output blended as on an SDR one on Vulkan too', None),
    Mark('libplacebo', 'Frame %d ahead rendered through the hooks',
         'libplacebo-0021-renderer-frames-ahead-through-hooks.patch',
         'the frames ahead at the output stage rendered through the stages before it', None),
    Mark('libplacebo', "outputs of '%.*s': frames are rendered ahead",
         'libplacebo-0022-custom-persist-keeps-frames-ahead.patch',
         "a shader's own output for the frame before, on the frames rendered ahead too", None),
    Mark('libplacebo', 'pl_gpu_record_create', 'libplacebo-0023-gpu-a-recording-gpu.patch',
         'GPU work recorded and issued later, in shares', None),
    Mark('libplacebo', 'Next frame ahead: on', 'libplacebo-0024-renderer-next-frame-rendered-ahead.patch',
         "the next frame's once-per-frame stages rendered in the refreshes before it is shown", None),
    Mark('libplacebo', 'pl_hdr_metadata_trim', 'libplacebo-0025-dovi-offsets-and-trims.patch',
         "Dolby Vision's offsets and trims, as options", None),
    Mark('libplacebo', 'hdr_source_gamut', 'libplacebo-0026-dovi-remaining-levels.patch',
         "Dolby Vision's scene black, source gamut and static light levels, as options", None),
    Mark('libplacebo', 'and %.0f-nit trims', 'libplacebo-0027-shaders-colorspace-trim-names-its-trims.patch',
         "the Dolby Vision trim in use named with the title's trims it comes from", None),
    Mark('libplacebo', 'surround_power', 'libplacebo-0028-shaders-colorspace-surround-correction.patch',
         "Room in the renderer's own colour mapping, as an option", None),
    Mark('libplacebo', 'levels_brightness', 'libplacebo-0029-shaders-colorspace-levels.patch',
         "Brightness, Contrast and Saturation in the renderer's own conversion to the output, as options", None),
    Mark('libplacebo', 'the detected peak kept', 'libplacebo-0030-renderer-keep-detected-peak.patch',
         "a screenshot that needs no peak detection leaving the picture's detected HDR peak as it is", None),
    Mark('libplacebo', 'frag_coord', 'libplacebo-0031-dispatch-fragment-coordinate-for-dithering.patch',
         "libplacebo's dither at a lower cost, its picture the same", None),
    Mark('mpv.exe', 'rendered through the shaders before it', '0011-vo_gpu_next-frames-ahead-of-the-frames-ahead.patch',
         'the frames after the frames ahead mapped for shaders that read them', None),
    Mark('mpv.exe', 'not uploaded again', '0012-vo_gpu_next-overlays-uploaded-only-when-they-change.patch',
         'subtitles and the OSD uploaded only when they change', None),
    Mark('mpv.exe', "vo-passes from the last frame's copy", '0013-vo-passes-read-without-waiting-for-the-vo.patch',
         'pass timings read without waiting for the video output', None),
    Mark('mpv.exe', "libplacebo's log level follows mpv's", '0014-placebo-log-level-follows-mpv-s.patch',
         "libplacebo's messages at the level mpv's log asks for now, not only at the video output's start", None),
    Mark('mpv.exe', 'Next frame ahead: %d frames mapped at a time', '0015-vo_gpu_next-next-frame-rendered-ahead.patch',
         "the next frame rendered ahead, as an option", None),
    Mark('mpv.exe', 'hdr-offsets', '0016-vo_gpu_next-hdr-offsets-and-trims.patch',
         "Dolby Vision's offsets and trims, as options", None),
    Mark('mpv.exe', 'hdr-scene-black', '0017-vo_gpu_next-hdr-remaining-levels.patch',
         "Dolby Vision's scene black, source gamut and static light levels, as options", None),
    Mark('mpv.exe', 'hdr-scene-ahead-state', '0018-player-hdr-scene-ahead.patch',
         "each HDR10 scene's peak and average measured ahead of playback, as an option", None),
    Mark('mpv.exe', 'The sound cannot be encoded as asked',
         '0019-vo_gpu_next-encoding-output.patch',
         "the renderer's picture written to a file, as a video output", None),
    Mark('mpv.exe', 'options taken together, all or nothing', '0020-player-set-options-in-one-renderer-update.patch',
         "a picture change's options set together, all or nothing, and reaching the renderer in one update", None),
    Mark('mpv.exe', "not an option of the screenshot's render", '0023-player-screenshot-options-of-its-own.patch',
         "a screenshot's own options of the renderer, for its render only", None),
    Mark('avcodec', "D3D11VA decode submitted at the frame's end",
         'ffmpeg-0003-d3d11va-submit-each-frame-s-decode-at-its-end.patch',
         "Direct3D 11 decoding submitted with each frame, so drawing it does not wait for the decoder", None),
    Mark('avcodec', 'The encoder takes pictures of %dx%d to', 'ffmpeg-0004-amfenc-the-sizes-the-encoder-takes.patch',
         "the picture sizes AMD's encoder takes, named where it refuses one", None),
)
PATCHES = Path(__file__).resolve().parents[1] / 'installer' / 'mpv-patches'    # in a checkout, not an install


def unmarked(patches=PATCHES):
    """The patches in `patches` (installer/mpv-patches) that MARKS gives no mark: build-mpv.sh stops on one."""
    marked = {mark.patch for mark in MARKS}
    return sorted(path.name for path in Path(patches).glob('*.patch') if path.name not in marked)


class NotOwnBuild(ValueError):
    """An mpv that is not the player's own build; the message says why, as a clause ('its libplacebo lacks …')."""


def placebo_names(names):
    """The libplacebo DLLs among `names` (a build's top-level files)."""
    return sorted(name for name in names if PLACEBO.fullmatch(name))


def names_problem(names):
    """Why the files `names` are not the player's own build by their names alone, or ''."""
    names = set(names)
    missing = [name for name in ('mpv.exe', RECORD, SUMS) if name not in names]
    if missing:
        return f"it is not the player's own build: it has no {' and no '.join(missing)}"
    placebo = placebo_names(names)
    if len(placebo) != 1:
        return ("it is not the player's own build: it has no libplacebo DLL" if not placebo else
                f"it is not the player's own build: it has {len(placebo)} libplacebo DLLs")
    return ''


# A folder's time can stay the same over changes made within one tick of a coarse clock: a folder changed this
# recently, or whose time is ahead of this clock, is listed again at every question.
SETTLED_NS = 2 * 10 ** 9


@lru_cache(maxsize=8)
def _files_at(folder, mtime):
    """The names of the files in `folder` as it was at `mtime` (its own modification time, which a file added,
    removed or renamed in it changes): the players ask about their mpv's folder at every picture change."""
    return tuple(sorted(entry.name for entry in os.scandir(folder) if entry.is_file()))


def _files(folder):
    """The names of the files in `folder`, listed again only when its time has changed or is recent; OSError when
    it cannot be read."""
    mtime = os.stat(folder).st_mtime_ns
    if time.time_ns() - mtime < SETTLED_NS:
        return _files_at.__wrapped__(str(folder), mtime)
    return _files_at(str(folder), mtime)


def _one(folder, names, pattern):
    found = [name for name in names if pattern.fullmatch(name)]
    return Path(folder) / found[0] if len(found) == 1 else None


def one_dll(folder, pattern):
    """The one DLL whose name `pattern` matches in `folder` (beside its mpv.exe), or None (none, or several)."""
    try:
        return _one(folder, _files(folder), pattern)
    except OSError:
        return None


def placebo_dll(folder):
    """The libplacebo DLL beside the mpv.exe in `folder`, or None (none, or several)."""
    return one_dll(folder, PLACEBO)


# The name of each file a mark is in, in a refused update's status and build-mpv.sh's message
FILE_NAMES = {'mpv.exe': 'mpv.exe', 'libplacebo': 'libplacebo', 'avcodec': 'FFmpeg'}


def lacking(folder, marks=MARKS):
    """The marks in `marks` that the build in `folder` lacks (a file it does not have lacks its marks)."""
    folder = Path(folder)
    contents = {}
    for kind, path in (('mpv.exe', folder / 'mpv.exe'), ('libplacebo', placebo_dll(folder)),
                       ('avcodec', one_dll(folder, AVCODEC))):
        if any(mark.file == kind for mark in marks):
            contents[kind] = path.read_bytes() if path is not None else b''     # OSError: no verdict
    return [mark for mark in marks if mark.text.encode('ascii') not in contents[mark.file]]


def lacking_text(missing):
    """A clause for a refused update: what the build lacks."""
    by_file = {}
    for mark in missing:
        by_file.setdefault(FILE_NAMES[mark.file], []).append(mark.change)
    return ' and '.join(f"its {name} lacks the player's change for {' and '.join(changes)}"
                        for name, changes in by_file.items())


def sums(text):
    """{file: SHA-256} of a SHA256SUMS text (sha256sum's format, as build-mpv.sh writes it)."""
    files = {}
    for line in text.splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            files[name.lstrip('*')] = digest.lower()
    return files


def own_build(folder, files, release):
    """Check that `folder` holds the player's own build `release` whose files are `files` ({name: SHA-256},
    already checked against the files): whole (whole_build), the release in luxacris-install.json, and
    every mark of MARKS. NotOwnBuild with the reason otherwise."""
    record = whole_build(folder, files)
    if record.get('release') != release:
        raise NotOwnBuild(f'its {RECORD} is for another build')
    missing = lacking(folder)
    if missing:
        raise NotOwnBuild(lacking_text(missing))


def whole_build(folder, files):
    """luxacris-install.json (a dict) of the build in `folder` whose files are `files` ({name: SHA-256},
    already checked against the files) when it is whole: the layout above, the same set and digests in
    SHA256SUMS, the digest of that SHA256SUMS in luxacris-install.json, and an mpv.exe that loads the
    libplacebo DLL beside it. NotOwnBuild with the reason otherwise."""
    folder = Path(folder)
    problem = names_problem(files)
    if problem:
        raise NotOwnBuild(problem)
    try:
        listed = sums((folder / SUMS).read_text(encoding='utf-8'))
        record = json.loads((folder / RECORD).read_text(encoding='utf-8'))
        if not isinstance(record, dict):
            raise ValueError
    except ValueError:      # an OSError is no verdict on the build: it propagates
        raise NotOwnBuild(f'its {SUMS} or {RECORD} cannot be read') from None
    if listed != {name: digest for name, digest in files.items() if name not in (SUMS, RECORD)}:
        raise NotOwnBuild(f'its files are not the set its {SUMS} lists')
    if record.get('digest') != f'sha256:{files[SUMS]}':
        raise NotOwnBuild(f'its {RECORD} is for another build')
    dll = placebo_names(files)[0]
    if dll.encode('ascii') not in (folder / 'mpv.exe').read_bytes():
        raise NotOwnBuild(f'its mpv.exe does not load its {dll}')
    return record


def checked_build(folder):
    """(release, '') of the build in `folder` when it is whole (whole_build, with a release tag), else (None,
    why not): a source checkout's .tools/mpv-patched (config.checkout_mpv, which asks once per process). Its
    marks are not asked for: an older build lacks a newer patch's, and what needs one says so (running_lacks).
    OSError: no verdict."""
    try:
        record = whole_build(folder, build_files(folder))
    except NotOwnBuild as error:
        return None, str(error)
    release = record.get('release')
    if not isinstance(release, str) or not re.fullmatch(r'\d{8}', release):
        return None, f'its {RECORD} names no build'
    return release, ''


def build_files(folder):
    """{name: SHA-256} of every file below `folder` (a build's own folder), by its path with '/'."""
    folder = Path(folder)
    found = {}
    for path in sorted(p for p in folder.rglob('*') if p.is_file()):
        with path.open('rb') as stream:
            found[path.relative_to(folder).as_posix()] = hashlib.sha256(stream.read()).hexdigest()
    return found


# ------------------------------------------------------------------ the players' check at start

@lru_cache(maxsize=8)
def _lacking_at(path, size, mtime, kind):
    return tuple(lacking(Path(path).parent, [mark for mark in MARKS if mark.file == kind]))


def running_lacks(mpv):
    """The libplacebo marks the mpv at `mpv` lacks: reads only its libplacebo DLL (about 1.4 MB, once per
    file and change); an mpv without one beside it (a stock, static build) lacks them all. () for no path."""
    if not mpv:
        return ()
    dll = placebo_dll(Path(mpv).parent)
    try:
        stat = dll.stat() if dll is not None else None
    except OSError:
        stat = None
    if stat is None:
        return tuple(mark for mark in MARKS if mark.file == 'libplacebo')
    try:
        return _lacking_at(str(dll), stat.st_size, stat.st_mtime_ns, 'libplacebo')
    except OSError:         # not readable now: no verdict, so no Warning (mpv itself loads it or fails)
        return ()


def carries(mpv, prefix):
    """Whether the mpv at `mpv` carries the patch whose file name starts with `prefix` (its mark is in the file it
    changes: the libplacebo DLL beside it, read as running_lacks reads it, FFmpeg's libavcodec DLL, or mpv.exe
    itself, each once per file and change); False for no path, a stock mpv (a static one, no libplacebo DLL beside
    it: its mpv.exe is not read), or no verdict."""
    mark = next(mark for mark in MARKS if mark.patch.startswith(prefix))
    folder = Path(mpv).parent if mpv else None
    path = None
    try:
        names = _files(folder) if folder is not None else ()
    except OSError:
        names = ()
    placebo = _one(folder, names, PLACEBO)
    if placebo is not None:
        path = {'mpv.exe': folder / 'mpv.exe', 'libplacebo': placebo,
                'avcodec': _one(folder, names, AVCODEC)}[mark.file]
    try:
        stat = path.stat() if path is not None else None
        return stat is not None and mark not in _lacking_at(str(path), stat.st_size, stat.st_mtime_ns, mark.file)
    except OSError:
        return False


def hdr_notice(mpv):
    """The HDR output page's Warning for the mpv at `mpv` when its libplacebo lacks a mark of MARKS, else ''."""
    effects = [mark.effect for mark in running_lacks(mpv) if mark.effect]
    if not effects:
        return ''
    return "This mpv is not the player's own build, so HDR video can look different: " + '; '.join(effects) + '.'


# ------------------------------------------------------------------ build-mpv.sh

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == 'marks':
        for patch in unmarked():
            print(f'{patch} has no mark in MARKS', file=sys.stderr)
        missing = lacking(args[1])
        for mark in missing:
            print(f"{FILE_NAMES[mark.file]} has no {mark.text} ({mark.patch})",
                  file=sys.stderr)
        return 1 if missing or unmarked() else 0
    if len(args) == 3 and args[0] == 'build':
        try:
            own_build(args[1], build_files(args[1]), args[2])
        except NotOwnBuild as error:
            print(f'{args[1]}: {error}', file=sys.stderr)
            return 1
        return 0
    print('usage: python -m luxacris.mpv_build marks <folder> | build <folder> <release>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
