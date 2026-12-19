# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The pictures guard: no film frame in the repository's pictures but the deck's (docs/deck/: one openly
licensed film, credited on each slide) and the website's panels cut out of two of its slides (credited
under them); every other tracked image, video or PDF is one the project draws,
or renders from synthetic input (docs/dev/third-party.md, "Images and clips").

Each tracked picture lies in a folder whose generator makes it (GENERATED) and is listed, with its SHA-256,
in tests/data/pictures.json: a new picture, or a changed one, fails until it is listed. After a generator
has run, and each new or changed picture has been looked at:
    python tests/test_shipped_images.py --update"""
import base64
import binascii
import urllib.parse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PICTURES = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.ico', '.svg', '.tif', '.tiff', '.avif', '.heic',
            '.heif', '.jxl', '.jp2', '.tga', '.psd', '.exr', '.hdr', '.dds',
            '.mkv', '.mp4', '.m4v', '.webm', '.mov', '.avi', '.wmv', '.mpg', '.mpeg', '.m2ts', '.mts', '.flv',
            '.ivf', '.y4m', '.ppm', '.pgm', '.pbm', '.pnm', '.pam', '.pfm', '.h264', '.264', '.h265', '.265', '.hevc',
            '.ogv', '.ogg', '.yuv', '.raw', '.r16')
MANIFEST = ROOT / 'tests/data/pictures.json'
# Where tracked pictures may live, and what makes them.
GENERATED = {
    'docs/user-guide/': 'scripts/capture_user_guide.py, from its synthetic clip',
    'docs/brand/png/': 'docs/brand/tools/build_brand.py',
    'docs/brand/mock-frame.png': 'docs/brand/tools/build_brand.py (synthetic_frame: a drawn gradient)',
    'docs/brand/svg/': 'docs/brand/tools/build_brand.py (the Breakout mark and the wordmark, vector only)',
    'luxacris/assets/': 'the Breakout mark (scripts/app_icon.py --assets)',
    'edge-extension/icons/': 'Material Design Icons through QtAwesome; app-*.png the Breakout mark',
    'tests/data/golden/inputs/': 'scripts/golden_frames.py --inputs, from synthetic scenes',
    'luxacris/calibration/': 'scripts/make_calibration.py, from ffmpeg testsrc2',
    'luxacris/shaders/luxacris-bluenoise128.r16': 'luxacris/dither.py (a generated blue-noise texture)',
    'site/player.jpg': 'off-screen player capture, synthetic mountain scene',
    'site/picture.jpg': 'off-screen picture settings capture, synthetic sunset',
    'site/post-processing.jpg': 'docs/user-guide/post-processing.png as JPEG',
    'site/preview.jpg': 'the dark lockup, website text and player capture',
    'site/breakout-lockup-dark.svg': 'the dark lockup from docs/brand/svg',
    'site/breakout-16.png': 'the 16 px mark from docs/brand/png',
    'site/breakout-32.png': 'the 32 px mark from docs/brand/png',
    'site/breakout-256.png': 'the 256 px mark from docs/brand/png',
    # the one open film, credited (third-party.md): these files and no folder
    'docs/deck/lux-acris.pdf': 'the deck, as its own export to PDF',
    'docs/deck/slides/double.png': 'a page of the deck, rendered and scaled, its film panels not scaled',
    'docs/deck/slides/deband.png': 'a page of the deck, rendered and scaled, its film panels not scaled',
    'docs/deck/slides/hdr.png': 'a page of the deck, rendered and scaled',
    'site/upscale-bilinear.jpg': 'the first film panel of docs/deck/slides/double.png, cut out unscaled',
    'site/upscale-double-max.jpg': 'the second film panel of docs/deck/slides/double.png, cut out unscaled',
    'site/upscale-original.jpg': 'the third film panel of docs/deck/slides/double.png, cut out unscaled',
    'site/deband-encode.jpg': 'the first film panel of docs/deck/slides/deband.png, cut out unscaled',
    'site/deband-deband.jpg': 'the second film panel of docs/deck/slides/deband.png, cut out unscaled',
    'site/deband-original.jpg': 'the third film panel of docs/deck/slides/deband.png, cut out unscaled',
}
# Documents that may embed pictures as data: URIs, and the sheet's one photo-like picture.
EMBEDS = {'docs/brand/concepts.html'}
FRAME = 'docs/brand/mock-frame.png'
# A data: URI of any type (an image's, application/octet-stream ..., or none): its type, its parameters (;base64 ...) and
# its payload, up to a quote, a bracket or a space; a base64 one may go on after spaces and line breaks. Glued to
# a word that ends in data ('metadata:'), the letter before it (else ''): such a one counts only when its bytes are
# a picture. Read after JSON's escaped slashes and line breaks are undone; what it holds is told by its bytes
# (picture_kind), not by its type.
DATA_URI = re.compile(r'(\w?)data:((?:[\w.+-]+/[\w.+-]+)?)((?:;[\w.=-]+)*),([^\s"\'()<>\\]*(?:\s+[A-Za-z0-9+/=_%-]+)*)',
                      re.IGNORECASE | re.ASCII)
URL_SAFE = str.maketrans('-_', '+/')
# The text files read for data: URIs
EMBEDDING = ('.html', '.htm', '.md', '.svg', '.css', '.js', '.cjs', '.mjs', '.json', '.py', '.txt', '.xml')


class NoList(Exception):
    """No list of tracked files: git is missing, or this is not a checkout."""


def git_files():
    """Every tracked file and every new one git does not ignore: a picture saved but not added counts too."""
    try:
        listed = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT,
                                capture_output=True, text=True, encoding='utf-8',
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError:
        raise NoList('git is not installed') from None
    if listed.returncode != 0:
        raise NoList('not a git checkout: no list of tracked files')
    return sorted({file for file in listed.stdout.split('\0') if file and (ROOT / file).is_file()})


def picture_kind(data):
    """What picture or video some bytes are by their first bytes ('png', 'jpeg', ...), or None. Signatures that
    plain text could start with are checked further (a BMP's reserved zero bytes, a DDS header's size)."""
    head = data[:HEAD]
    if head.startswith(PNG_SIGNATURE):
        return 'png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    if head.startswith(b'%PDF-'):
        return 'pdf'
    if head.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if head.startswith(b'RIFF') and head[8:12] in (b'WEBP', b'AVI '):
        return 'webp' if head[8:12] == b'WEBP' else 'avi'
    if head.startswith((b'II*\0', b'MM\0*')):
        return 'tiff'
    if head[4:8] == b'ftyp':
        return 'iso media'                  # MP4, MOV, HEIC, AVIF
    if head.startswith(b'\x1a\x45\xdf\xa3'):
        return 'matroska'                   # MKV, WebM
    if head.startswith(b'YUV4MPEG2'):
        return 'y4m'
    if head.startswith((b'\xff\x0a', b'\0\0\0\x0cJXL ')):
        return 'jpeg xl'
    if head.startswith(b'8BPS'):
        return 'psd'
    if head.startswith(b'BM') and head[6:10] == bytes(4):
        return 'bmp'
    if head.startswith((b'\0\0\1\0', b'\0\0\2\0')):
        return 'ico'                        # and its cursor form
    if head.startswith((b'\0\0\1\xba', b'\0\0\1\xb3')):
        return 'mpeg'                       # a program stream, or a bare MPEG-1/2 video stream
    if len(head) > 376 and head[0] == head[188] == head[376] == 0x47 and any(b < 9 for b in head[:188]):
        return 'mpeg-ts'                    # three 188-byte packets, binary
    if len(head) > 388 and head[4] == head[196] == head[388] == 0x47 and any(b < 9 for b in head[4:196]):
        return 'mpeg-ts'                    # a Blu-ray's (M2TS): a 4-byte time before each packet
    if head.startswith(b'\x30\x26\xb2\x75\x8e\x66\xcf\x11'):
        return 'asf'                        # WMV, WMA
    if head.startswith(b'FLV\x01'):
        return 'flv'
    if head.startswith((b'\0\0\0\x0cjP  \r\n', b'\xff\x4f\xff\x51')):
        return 'jpeg 2000'
    if head.startswith(b'\x76\x2f\x31\x01'):
        return 'exr'
    if head.startswith(b'qoif'):
        return 'qoi'
    if head.startswith(b'DDS ') and head[4:8] == b'\x7c\0\0\0':
        return 'dds'
    if re.match(rb'P[1-7Ff]\s+\d|P7\s+WIDTH', head):
        return 'netpbm'                     # PBM, PGM, PPM, PAM, PFM
    if head.startswith(b'OggS'):
        return 'ogg'
    if head.startswith(b'DKIF'):
        return 'ivf'
    if head.startswith(b'\0\0\0\1') and len(head) > 5 and (head[4] & 0x1f == 7 or head[4:6] == b'\x40\x01'):
        return 'annex b'                    # a bare H.264 (SPS) or HEVC (VPS) stream
    return None


def base64_bytes(payload):
    """A base64 payload's bytes, read forgivingly (spaces and line breaks, %XX escapes, the URL-safe letters - and
    _, missing padding), or None when it still is not base64. Words after it are left out if the whole is not."""
    parts = payload.split()
    for part in (payload, parts[0] if parts else ''):
        text = urllib.parse.unquote(re.sub(r'\s', '', part)).translate(URL_SAFE).rstrip('=')
        try:
            return base64.b64decode(text + '=' * (-len(text) % 4), validate=True)
        except (binascii.Error, ValueError):
            continue
    return None


def embedded(text):
    """[(declared type, bytes)] of the data: URIs in a text whose bytes are a picture, or whose type says image or
    video. A base64 payload that cannot be read counts with no bytes when its type says image or video (never
    skipped); a payload without base64 (%XX escaped bytes) counts when its bytes are a picture. The text is read
    as it is and, when it has %XX escapes, unescaped too (a URI inside an escaped one, such as an SVG's)."""
    text = text.replace('\\/', '/').replace('\\u002f', '/').replace('\\u002F', '/')
    text = text.replace('\\r', '\r').replace('\\n', '\n')
    out, seen = [], set()
    for each in [text] + ([urllib.parse.unquote(text)] if '%' in text else []):
        found = []
        for glued, kind, params, payload in DATA_URI.findall(each):
            kind = kind.lower()
            image = kind.startswith(('image/', 'video/')) and not glued
            if params.lower().endswith(';base64'):
                data = base64_bytes(payload)
                if data is None:
                    data = b''                  # unreadable: counted, its bytes unknown
                if picture_kind(data) or image:
                    found.append((kind, data))
            else:
                data = urllib.parse.unquote_to_bytes(payload.split()[0] if payload.split() else '')
                if picture_kind(data):
                    found.append((kind, data))
        out += [item for item in found if item not in seen]
        seen.update(found)
    return out


def tracked(*suffixes):
    try:
        files = git_files()
    except NoList as error:
        pytest.skip(str(error))
    return [file for file in files if file.lower().endswith(suffixes)]


def digest(file):
    """A picture's SHA-256, an SVG's (text) with CRLF read as LF so that every checkout gives the same."""
    data = (ROOT / file).read_bytes()
    return hashlib.sha256(data.replace(b'\r\n', b'\n') if file.lower().endswith('.svg') else data).hexdigest()


def listed_pictures():
    return json.loads(MANIFEST.read_text(encoding='utf-8')) if MANIFEST.exists() else {}


def tracked_pictures():
    """Every tracked picture or video: by its suffix, or by its first bytes whatever its name."""
    out = []
    for file in tracked(''):
        if file.lower().endswith(PICTURES):
            out.append(file)
        else:
            with open(ROOT / file, 'rb') as handle:
                if picture_kind(handle.read(HEAD)):
                    out.append(file)
    return out


def test_every_tracked_picture_is_one_the_project_makes():
    pictures = tracked_pictures()
    assert pictures
    stray = [file for file in pictures if not file.startswith(tuple(GENERATED))]
    assert stray == [], 'a picture outside the generated folders (could it show a film?): ' + ', '.join(stray)


def test_every_picture_is_listed_with_its_digest():
    """A picture saved into a generated folder by hand, or one overwritten there, is not trusted for its
    folder: it fails until it is listed in tests/data/pictures.json (`--update`, after looking at it)."""
    pictures, listed = tracked_pictures(), listed_pictures()
    new = [file for file in pictures if file not in listed]
    changed = [file for file in pictures if file in listed and listed[file] != digest(file)]
    gone = [file for file in listed if file not in pictures]
    assert not (new or changed or gone), (
        f'pictures not as listed in {MANIFEST.relative_to(ROOT).as_posix()} (look at each, then run '
        f'"python tests/test_shipped_images.py --update"): new {new}, changed {changed}, no longer there {gone}')


def update():
    """Write tests/data/pictures.json from the tree; print what changed. Refuses a picture outside GENERATED."""
    pictures = tracked_pictures()
    stray = [file for file in pictures if not file.startswith(tuple(GENERATED))]
    if stray:
        sys.exit('outside the generated folders, not listed: ' + ', '.join(stray))
    old, new = listed_pictures(), {file: digest(file) for file in pictures}
    for file in sorted(set(old) | set(new)):
        if old.get(file) != new.get(file):
            print(('new' if file not in old else 'gone' if file not in new else 'changed') + ': ' + file)
    MANIFEST.write_text(json.dumps(new, indent=0, sort_keys=True) + '\n', encoding='utf-8', newline='\n')


def test_the_brand_folders_hold_the_chosen_mark_alone():
    """docs/brand/png and svg hold the Breakout mark's files and the wordmark, and the tools draw that mark
    alone: the concepts it was chosen from are not part of the tree (design-code.md, Logo usage)."""
    files = [f for f in tracked('') if f.startswith(('docs/brand/png/', 'docs/brand/svg/'))]
    assert files
    others = [f for f in files if not f.split('/')[-1].startswith(('breakout', 'wordmark'))]
    assert others == [], others
    sys.path.insert(0, str(ROOT / 'docs/brand/tools'))
    try:
        import concepts
    finally:
        sys.path.remove(str(ROOT / 'docs/brand/tools'))
    assert [key for key, *_ in concepts.CONCEPTS] == ['breakout']


def test_no_document_embeds_a_film_frame():
    """Pictures embedded in tracked pages, docs, SVGs, style sheets and scripts (data: URIs): only the brand
    sheet has any, and there each is a file of docs/brand/png, the drawn frame (FRAME, once) or a glyph (48 px
    at most), and no JPEG: never a screenshot of a film."""
    frame = (ROOT / FRAME).read_bytes()
    brand_pngs = {path.read_bytes() for path in (ROOT / 'docs/brand/png').glob('*.png')}
    found = {}
    for file in tracked(*EMBEDDING):
        if file == 'tests/test_shipped_images.py':
            continue                                      # this guard's own made-up examples (a few bytes each)
        pictures = embedded((ROOT / file).read_text(encoding='utf-8', errors='replace'))
        if pictures:
            found[file] = pictures
    assert set(found) <= EMBEDS, f'pictures embedded outside {sorted(EMBEDS)}: {sorted(set(found) - EMBEDS)}'
    assert found, 'the brand sheet embeds its mock-ups'
    for file, items in found.items():
        kinds = {picture_kind(data) for _, data in items}
        assert kinds <= {'png'}, (file, kinds)              # by the bytes, whatever the type says
        pictures = [data for _, data in items]
        assert pictures.count(frame) == 1, f'{file} embeds {FRAME} {pictures.count(frame)} times'
        for picture in pictures:
            width, height = struct.unpack('>II', picture[16:24])
            assert picture in brand_pngs or picture == frame or max(width, height) <= 48, (file, width, height)
    assert not list((ROOT / 'docs/brand/png').glob('before-*'))
    tool = (ROOT / 'docs/brand/tools/build_brand.py').read_text(encoding='utf-8')
    assert 'docs/user-guide' not in tool and 'synthetic_frame()' in tool


# What a shipped PNG may hold: its pixels and how to show them, no text or metadata (no author, software,
# EXIF or colour profile names).
PNG_CHUNKS = {b'IHDR', b'PLTE', b'tRNS', b'pHYs', b'IDAT', b'IEND', b'gAMA', b'sRGB', b'cHRM'}



PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
HEAD = 400          # the bytes picture_kind reads: an MPEG transport stream shows itself in three packets


def png_chunks(data):
    assert data.startswith(PNG_SIGNATURE)
    at, kinds = 8, []
    while at + 8 <= len(data):
        length, kind = struct.unpack('>I4s', data[at:at + 8])
        kinds.append(kind)
        at += 12 + length
    return kinds


def test_every_png_holds_only_its_picture():
    """Every tracked PNG, and every PNG the brand sheet embeds, has only PNG_CHUNKS."""
    pictures = {file: (ROOT / file).read_bytes() for file in tracked('.png')}
    for file in EMBEDS:
        for _, data in embedded((ROOT / file).read_text(encoding='utf-8')):
            if picture_kind(data) == 'png':
                pictures[f'{file} (embedded)'] = data
    assert len(pictures) > 40
    extra = {file: sorted({k.decode('latin-1') for k in png_chunks(data)} - {k.decode() for k in PNG_CHUNKS})
             for file, data in pictures.items()}
    extra = {file: kinds for file, kinds in extra.items() if kinds}
    assert not extra, f'PNG chunks beyond the picture: {extra}'


def test_the_png_check_sees_a_text_chunk():
    head = PNG_SIGNATURE + struct.pack('>I', 13) + b'IHDR' + bytes(17)
    text = struct.pack('>I', 4) + b'tEXt' + b'a\0bc' + bytes(4)
    assert b'tEXt' in png_chunks(head + text) and b'tEXt' not in PNG_CHUNKS


def test_the_embed_check_reads_style_sheets_and_scripts():
    """A data: URI in extension CSS or JavaScript is read like one in a page, with or without parameters."""
    assert {'.css', '.js'} <= set(EMBEDDING)
    jpeg, png = base64.b64encode(b'\xff\xd8\xff\xe0 JFIF').decode(), base64.b64encode(PNG_SIGNATURE).decode()
    css = f'.x{{background:url(data:image/jpeg;charset=utf-8;base64,{jpeg})}}'
    assert [picture_kind(d) for _, d in embedded(css)] == ['jpeg']
    assert [picture_kind(d) for _, d in embedded(f"img.src = 'data:image/PNG;base64,{png}'")] == ['png']


@pytest.mark.parametrize('form', ['{"src": "data:image\\/jpeg;base64,{b}"}',       # JSON's escaped slash
                                  'url(data:image/jpeg;base64, {b})',                 # a space after base64,
                                  'data:application/octet-stream;base64,{b}',         # another type
                                  'data:text/plain;base64,{b}'])
def test_the_embed_check_reads_a_picture_by_its_bytes(form):
    b = base64.b64encode(b'\xff\xd8\xff\xe0 JFIF of a film').decode()
    assert [picture_kind(d) for _, d in embedded(form.replace('{b}', b))] == ['jpeg']
    assert embedded('data:application/octet-stream;base64,' + base64.b64encode(b'plain bytes').decode()) == []
    assert embedded('metadata:image/foo;base64,abcd') == []
    jpeg = base64.b64encode(FRAME_BYTES).decode()
    assert [picture_kind(d) for _, d in embedded(f'metadata:image/jpeg;base64,{jpeg}')] == ['jpeg']
    assert [picture_kind(d) for _, d in embedded(f'"thumb_data:image/jpeg;base64,{jpeg}"')] == ['jpeg']


FRAME_BYTES = b'\xff\xd8\xff\xe0' + b'JFIF bytes of a film frame' * 3


@pytest.mark.parametrize('form', [
    lambda b: 'data:image/jpeg;base64,' + b.replace('/', '%2F').replace('+', '%2B'),       # %XX escapes
    lambda b: 'data:image/jpeg;base64,' + base64.urlsafe_b64encode(FRAME_BYTES).decode(),  # URL-safe letters
    lambda b: 'data:image/jpeg;base64,' + b.rstrip('='),                                   # no padding
    lambda b: f'"data:image\\u002fjpeg;base64,{b}"',                                       # JSON's \u002f
    lambda b: f'see data:image/jpeg;base64,{b} for a frame',                               # words after it
    lambda b: 'data:image/jpeg;base64,' + '\n'.join(b[i:i + 20] for i in range(0, len(b), 20)),
    lambda b: '"data:image/jpeg;base64,' + '\\n'.join(b[i:i + 21] for i in range(0, len(b), 21)) + '"',  # JSON's \n
    lambda b: 'data:image/svg+xml,' + urllib.parse.quote(f'<svg><image href="data:image/jpeg;base64,{b}"/></svg>'),
    lambda b: 'data:application/octet-stream,' + urllib.parse.quote_from_bytes(FRAME_BYTES),  # not base64
])
def test_the_embed_check_reads_a_payload_forgivingly(form):
    b = base64.b64encode(FRAME_BYTES).decode()
    assert [picture_kind(d) for _, d in embedded(form(b))] == ['jpeg']


@pytest.mark.parametrize('text', ['data:image/jpeg;base64,!!!!', 'data:image/jpeg;base64,abc',
                                  'data:video/mp4;base64,a', 'data:image/png;base64,'])
def test_an_unreadable_picture_payload_counts(text):
    """A payload declared a picture that is not one (or not base64 at all) is found, with no known kind: the
    check fails on it instead of skipping it."""
    assert [picture_kind(d) for _, d in embedded(text)] == [None]


def test_a_picture_is_found_by_its_bytes_whatever_its_name():
    assert picture_kind(b'\xff\xd8\xff\xe1 Exif') == 'jpeg' and picture_kind(b'\x1a\x45\xdf\xa3 x') == 'matroska'
    assert picture_kind(b'plain text') is None


@pytest.mark.parametrize('head, kind', [
    (b'BM6\x00\x0c\x00\x00\x00\x00\x00\x36\x00\x00\x00\x28\x00', 'bmp'), (b'\0\0\1\0\1\0\x30\x30', 'ico'),
    (b'\0\0\1\xba\x44\0\x04', 'mpeg'), (b'\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9', 'asf'),
    (b'FLV\x01\x05\0\0\0\x09', 'flv'), (b'\0\0\0\x0cjP  \r\n\x87\n', 'jpeg 2000'),
    (b'\x76\x2f\x31\x01\x02\0\0\0', 'exr'), (b'qoif\0\0\x01\0', 'qoi'), (b'DDS \x7c\0\0\0\x07\x10', 'dds'),
    ((b'\x47\x40\0\x10\0' + b'\xff' * 183) * 3, 'mpeg-ts'),
    ((b'\0\0\0\0\x47\x40\0\x10\0' + b'\xff' * 183) * 3, 'mpeg-ts'),             # 192-byte packets (M2TS)
    (b'P6\n640 360\n255\n', 'netpbm'), (b'P7\nWIDTH 4\n', 'netpbm'), (b'PF\n4 4\n-1.0\n', 'netpbm'),
    (b'OggS\0\x02', 'ogg'), (b'DKIF\0\0\x20\0VP90', 'ivf'),
    (b'\0\0\0\1\x67\x64\0\x28', 'annex b'), (b'\0\0\0\1\x40\x01\x0c\x01', 'annex b'),
    (b'%PDF-1.7\n', 'pdf'),
])
def test_more_picture_and_video_kinds_are_told_by_their_bytes(head, kind):
    assert picture_kind(head + bytes(32)) == kind


@pytest.mark.parametrize('text', ['BMW and BM25 scores, a text file', 'BM\n', 'DDS is a texture format',
                                  'G' * 400, 'qoi is a format', 'P1 is a page', 'PF is short for', 'Ogg is a format'])
def test_text_with_a_signature_s_letters_is_no_picture(text):
    assert picture_kind(text.encode()) is None


def test_the_list_sees_a_changed_picture(tmp_path, monkeypatch):
    """digest() is what the list holds: one changed byte changes it; an SVG's line endings do not."""
    monkeypatch.setattr(sys.modules[__name__], 'ROOT', tmp_path)
    (tmp_path / 'a.png').write_bytes(b'\x89PNG one')
    (tmp_path / 'b.svg').write_bytes(b'<svg>\r\n</svg>')
    first = digest('a.png'), digest('b.svg')
    (tmp_path / 'a.png').write_bytes(b'\x89PNG two')
    (tmp_path / 'b.svg').write_bytes(b'<svg>\n</svg>')
    assert digest('a.png') != first[0] and digest('b.svg') == first[1]


if __name__ == '__main__':
    if sys.argv[1:] != ['--update']:
        sys.exit(__doc__)
    update()
