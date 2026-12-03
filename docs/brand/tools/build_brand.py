# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Build the Lux Acris brand sheet: the Breakout mark's docs/brand/svg and docs/brand/png, and concepts.html.

    .venv/Scripts/python.exe docs/brand/tools/build_brand.py

Offscreen Qt only: images are drawn in memory, no window is shown and nothing
takes focus (docs/dev/testing.md). Output is deterministic for a given Qt version.
"""
import base64
import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from geometry import ROOT, Art, app, png_bytes, render_svg  # noqa: E402

app()

from PySide6.QtCore import QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402

import concepts as C  # noqa: E402
import wordmark  # noqa: E402
from luxacris import design_tokens as T  # noqa: E402
from luxacris.brand import BRAND as NAME  # noqa: E402

BRAND = ROOT / 'docs' / 'brand'
SVG_DIR, PNG_DIR = BRAND / 'svg', BRAND / 'png'
SIZES = (16, 24, 32, 48, 256)
TASKBAR = {'light': ('#eef0f3', '#dcdde0', '#ffffffb3', '#7a7a7a'),
           'dark': ('#1c1c1e', '#2c2c2e', '#ffffff14', '#9a9a9a')}


def b64(data, mime='image/png'):
    return f'data:{mime};base64,{base64.b64encode(data).decode()}'


def save_png(name, image):
    data = png_bytes(image)
    (PNG_DIR / name).write_bytes(data)
    return data


def scaled(image, k):
    return image.scaled(image.width() * k, image.height() * k, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.FastTransformation)


# --- Wordmark ------------------------------------------------------------------

def wordmark_art(colour, cap=80, pad=0):
    path, width, height = wordmark.placed(pad, pad, cap)
    art = Art(width + 2 * pad, height + 2 * pad)
    art.add(path, colour)
    return art


def lockup_svg(key, dark, prefix):
    """Icon + wordmark, side by side. The icon is the 256 px drawing at 96 units."""
    icon = C.icon(key, 256).svg(prefix=prefix + 'i')
    inner = icon.replace('<svg ', '<svg x="0" y="0" ', 1).replace('width="256" height="256"', 'width="96" height="96"')
    cap = 42
    path, width, height = wordmark.placed(0, 0, cap)
    gap = 26
    from PySide6.QtGui import QTransform
    path = QTransform.fromTranslate(96 + gap, (96 - cap) / 2).map(path)
    colour = T.INK_50 if dark else T.INK_900
    art = Art(96 + gap + width, 96)
    art.add(path, colour)
    return art.svg(prefix=prefix, extra=inner)


# --- Taskbar and Explorer mocks ----------------------------------------------------

def placeholder(painter, x, y, colour, glyph_colour, kind):
    """A generic app icon: a rounded square with a simple shape (no real brand)."""
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawRoundedRect(QRectF(x + 1, y + 1, 22, 22), 5, 5)
    painter.setBrush(QColor(glyph_colour))
    if kind == 0:
        painter.drawEllipse(QRectF(x + 7, y + 7, 10, 10))
    elif kind == 1:
        painter.drawRect(QRectF(x + 6, y + 8, 12, 8))
    else:
        painter.drawRoundedRect(QRectF(x + 6, y + 6, 12, 12), 2, 2)


def taskbar(key, theme):
    bg, line, active_bg, pill = TASKBAR[theme]
    image = QImage(312, 48, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(bg))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(0, 0, 312, 1, QColor(line))
    ph, gl = ('#c3c6cc', '#f5f6f8') if theme == 'light' else ('#46464c', '#6a6a72')
    x = 12
    for i in range(3):
        placeholder(p, x + 10, 12, ph, gl, i)
        x += 44
    # The player, active (window in front), then the local player, running.
    c = QColor(active_bg[:7])
    c.setAlpha(int(active_bg[7:], 16))
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(x + 2, 4, 40, 40), 4, 4)
    p.drawImage(x + 10, 12, render_svg(C.icon(key, 24).svg(), 24))
    p.setBrush(QColor('#0067c0' if theme == 'light' else '#4cc2ff'))
    p.drawRoundedRect(QRectF(x + 14, 42, 16, 3), 1.5, 1.5)
    x += 44
    p.drawImage(x + 10, 12, render_svg(C.icon(key, 24, local=True).svg(), 24))
    p.setBrush(QColor(pill))
    p.drawRoundedRect(QRectF(x + 19, 42, 6, 3), 1.5, 1.5)
    x += 44
    placeholder(p, x + 10, 12, ph, gl, 1)
    p.end()
    return image


def explorer(key, theme):
    """Explorer details rows with the local player's 16 px file icon."""
    bg, fg, sel = ('#ffffff', '#1a1a1a', '#cce8ff') if theme == 'light' else ('#191919', '#f0f0f0', '#0f3a5c')
    image = QImage(232, 66, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(bg))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    font = QFont('Segoe UI', 9)
    font.setPixelSize(12)
    p.setFont(font)
    icon16 = render_svg(C.icon(key, 16, local=True).svg(), 16)
    for i, name in enumerate(('Holiday 2025.mkv', 'Film (UHD).m2ts', 'Concert.mp4')):
        y = 3 + i * 21
        if i == 1:
            p.fillRect(0, y - 1, 232, 21, QColor(sel))
        p.drawImage(6, y + 2, icon16)
        p.setPen(QColor(fg))
        p.drawText(QRect(30, y, 200, 20), Qt.AlignmentFlag.AlignVCenter, name)
    p.end()
    return image


# --- Glyphs for the UI mock ---------------------------------------------------------

def glyph(name, colour='#ffffff', px=48):
    from luxacris import icons
    image = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    icons.icon('mdi6.' + name, color=colour).paint(p, QRect(0, 0, px, px))
    p.end()
    return b64(png_bytes(image))


def synthetic_frame(width=1280, height=720):
    """The mocks' video frame: the user guide's synthetic scene (scripts/capture_user_guide.py's
    clip: a dusk sky over a dark band, on the same curve), drawn here so no film frame is shown. The sky is
    computed in floating point and dithered to 8 bits (triangular noise of one level, from a fixed
    seed), as a dithered player output is: an 8-bit gradient drawn straight shows steps."""
    import random
    rng = random.Random(2029)     # a fixed seed: the frame is the same on every build
    stops = [(QColor(c).red(), QColor(c).green(), QColor(c).blue()) for c in ('#16213e', '#7a4069', '#f5a65b')]
    band = round(height * 760 / 1080)

    def sky(y):
        # The quadratic through the three colours at the top, the middle and the horizon (as the clip's
        # sky): no kink in the slope at the middle colour.
        t = y / max(1, band - 1)
        a, b, c = (2 * t - 1) * (t - 1), -4 * t * (t - 1), t * (2 * t - 1)
        return [a * p + b * q + c * r for p, q, r in zip(*stops)]

    dark = QColor('#10141c')
    data = bytearray(bytes((dark.blue(), dark.green(), dark.red(), 255)) * (width * height))
    for y in range(band):
        r, g, b = sky(y)
        row = y * width * 4
        for x in range(row, row + width * 4, 4):        # Format_RGB32: B, G, R, A in memory
            data[x + 2], data[x + 1], data[x] = (min(255, max(0, int(v + rng.random() - rng.random() + 0.5)))
                                                 for v in (r, g, b))
    return QImage(bytes(data), width, height, width * 4, QImage.Format.Format_RGB32).copy()


FRAME = BRAND / 'mock-frame.png'     # CC BY, as the documentation's pictures (REUSE.toml); not a mark


def frame_png():
    """The mock frame as a lossless PNG (a JPEG's blocks would step the dithered sky again)."""
    data = png_bytes(synthetic_frame())
    FRAME.write_bytes(data)
    return b64(data)


# --- Page -----------------------------------------------------------------------------

def img(data, cls='px', alt=''):
    return f'<img class="{cls}" src="{b64(data)}" alt="{html.escape(alt)}">'


def zoom(data, k, alt=''):
    return f'<img class="zoom" data-k="{k}" src="{b64(data)}" alt="{html.escape(alt)}">'


def build():
    SVG_DIR.mkdir(parents=True, exist_ok=True)
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for old in list(SVG_DIR.glob('*.svg')) + list(PNG_DIR.glob('*.png')) + list(PNG_DIR.glob('*.jpg')):
        old.unlink()
    (SVG_DIR / 'wordmark.svg').write_text(wordmark_art(T.INK_900, pad=0).svg(title=NAME), encoding='utf-8')
    (SVG_DIR / 'wordmark-light.svg').write_text(wordmark_art(T.INK_50).svg(title=NAME), encoding='utf-8')
    wm_path, wm_w, wm_h = wordmark.placed(0, 0, 80)
    from geometry import svg_d
    wm_symbol = f'<symbol id="wm" viewBox="0 0 {wm_w:.1f} {wm_h:.1f}"><path fill-rule="evenodd" d="{svg_d(wm_path)}"/></symbol>'

    sections = []
    for key, name, _, why in C.CONCEPTS:
        files = {}
        for local in (False, True):
            suffix = '-local' if local else ''
            for n in SIZES:
                art = C.icon(key, n, local)
                svg = art.svg(prefix=f'{key}{suffix}{n}', title=f'{NAME} {name} {n}px')
                if n != 48:
                    fname = f'{key}{suffix}.svg' if n == 256 else f'{key}{suffix}-{n}.svg'
                    (SVG_DIR / fname).write_text(svg, encoding='utf-8')
                files[(local, n)] = save_png(f'{key}{suffix}-{n}.png', render_svg(svg, n))
        mono = C.icon(key, 256, mono=T.INK_900).svg(prefix=key + 'm', title=f'{NAME} {name} monochrome')
        (SVG_DIR / f'{key}-mono.svg').write_text(mono, encoding='utf-8')
        mono16 = save_png(f'{key}-mono-16.png', render_svg(C.icon(key, 16, mono=T.INK_900).svg(), 16))
        mono16w = save_png(f'{key}-mono-16-white.png', render_svg(C.icon(key, 16, mono=T.WHITE).svg(), 16))
        for dark in (True, False):
            lk = lockup_svg(key, dark, f'{key}L{int(dark)}')
            (SVG_DIR / f'{key}-lockup-{"dark" if dark else "light"}.svg').write_text(lk, encoding='utf-8')
        bars = {t: save_png(f'{key}-taskbar-{t}.png', taskbar(key, t)) for t in TASKBAR}
        rows = {t: save_png(f'{key}-explorer-{t}.png', explorer(key, t)) for t in TASKBAR}

        full_dark = C.icon(key, 256).svg(prefix=key + 'fd')
        mono_white = C.icon(key, 256, mono=T.WHITE).svg(prefix=key + 'mw')
        local_full = C.icon(key, 256, local=True).svg(prefix=key + 'lf')

        def sizes_row(local, theme):
            cells = ''.join(f'<figure>{img(files[(local, n)], alt=f"{n}px")}<figcaption>{n}</figcaption></figure>'
                            for n in SIZES[:-1])
            return f'<div class="strip {theme}">{cells}</div>'

        big256 = ''.join(f'<figure class="strip {th}">{img(files[(lo, 256)], alt="256px")}<figcaption>256{" local" if lo else ""}</figcaption></figure>'
                         for lo in (False, True) for th in ('light', 'dark'))
        zooms = ''.join(f'<figure>{zoom(files[(local, n)], 6 if n == 16 else 4)}'
                        f'<figcaption>{"local " if local else ""}{n} px &times;{6 if n == 16 else 4}</figcaption></figure>'
                        for local in (False, True) for n in (16, 24))
        lockups = ''.join(f'<div class="lockup {"dark" if d else "light"}">{lockup_svg(key, d, f"{key}H{int(d)}")}</div>'
                          for d in (True, False))
        sections.append(f'''
<section class="concept" id="{key}">
  <h2>{html.escape(name)}</h2>
  <p class="why">{html.escape(why)}</p>
  <div class="hero">
    <div class="card dark big">{full_dark}<span>colour, dark</span></div>
    <div class="card light big">{C.icon(key, 256).svg(prefix=key + 'fl')}<span>colour, light</span></div>
    <div class="card light">{mono}<span>one colour</span></div>
    <div class="card dark">{mono_white}<span>one colour, reversed</span></div>
    <div class="card light">{local_full}<span>local-files launcher</span></div>
  </div>
  <h3>Real PNGs at 16 / 24 / 32 / 48 / 256 px (shown 1:1 on your screen)</h3>
  <div class="pair"><div><p class="lbl">Player (LuxAcris-Browser.exe)</p>{sizes_row(False, 'light')}{sizes_row(False, 'dark')}</div>
  <div><p class="lbl">Local files (LuxAcris.exe)</p>{sizes_row(True, 'light')}{sizes_row(True, 'dark')}</div></div>
  <div class="big256">{big256}</div>
  <h3>Pixel check: 16 and 24 px, enlarged without smoothing</h3>
  <div class="zooms">{zooms}
    <figure><span class="monobox light">{zoom(mono16, 6)}</span><figcaption>one colour 16 px</figcaption></figure>
    <figure><span class="monobox dark">{zoom(mono16w, 6)}</span><figcaption>reversed 16 px</figcaption></figure></div>
  <h3>In place: taskbar (player active, local player running) and Explorer file list</h3>
  <div class="inplace">
    <figure>{img(bars['light'])}<figcaption>light taskbar</figcaption></figure>
    <figure>{img(bars['dark'])}<figcaption>dark taskbar</figcaption></figure>
    <figure>{img(rows['light'])}<figcaption>Explorer, light</figcaption></figure>
    <figure>{img(rows['dark'])}<figcaption>Explorer, dark</figcaption></figure>
  </div>
  <div class="inplace">
    <figure>{zoom(bars['light'], 2)}<figcaption>light taskbar &times;2</figcaption></figure>
    <figure>{zoom(bars['dark'], 2)}<figcaption>dark taskbar &times;2</figcaption></figure>
  </div>
  <h3>Lockup with the wordmark</h3>
  <div class="lockups">{lockups}</div>
</section>''')

    # In-context mocks, over a synthetic frame (never a film's).
    frame = frame_png()
    g = {n: glyph(n) for n in ('play', 'skip-previous', 'skip-next', 'volume-high', 'information-outline',
                               'closed-caption', 'cog', 'rectangle-outline', 'fullscreen', 'chevron-left',
                               'chevron-right', 'compare')}
    status_icons = {k: glyph(getattr(T, k + '_ICON')[5:], getattr(T, k), 40) for k in ('ERROR', 'WARNING', 'INFO')}
    page = PAGE.format(
        css=CSS.replace('#5a5a60', T.SEEK_TRACK).replace('#5a5a62', T.SWITCH_TRACK_OFF) + f'.screen{{background-image:url({frame})}}', wm_symbol=wm_symbol, wm_w=f'{wm_w:.1f}', wm_h=f'{wm_h:.1f}', sections=''.join(sections), swatches=swatches(),
        contrast=contrast_html(), mock_main=mock(frame, g, panel=False), mock_panel=mock(frame, g, panel=True),
        status=status_html(status_icons), ext=extension_mock(), rec=RECOMMENDATION,
        toc=''.join(f'<a href="#{k}">{html.escape(n)}</a>' for k, n, _, _ in C.CONCEPTS))
    (BRAND / 'concepts.html').write_text(page, encoding='utf-8')
    total = sum(f.stat().st_size for f in PNG_DIR.iterdir())
    print(f'concepts.html {len(page) / 1024:.0f} KiB; png/ {total / 1024:.0f} KiB in {len(list(PNG_DIR.iterdir()))} files')


def swatches():
    groups = [('Ink (black base)', ['INK_950', 'INK_900', 'INK_850', 'INK_800', 'INK_700', 'INK_600', 'INK_500',
                                     'INK_400', 'INK_300', 'INK_200', 'INK_100', 'INK_50']),
              ('Beam yellow', ['YELLOW_200', 'YELLOW_300', 'YELLOW_400', 'YELLOW_500', 'YELLOW_700']),
              ('Breach orange', ['ORANGE_300', 'ORANGE_500', 'ORANGE_600', 'ORANGE_800']),
              ('Status (never yellow/orange)', ['ROSE_400', 'ROSE_900', 'VIOLET_300', 'VIOLET_900', 'BLUE_300',
                                                'BLUE_900', 'GREEN_300', 'GREEN_900'])]
    out = []
    for title, names in groups:
        chips = ''.join(f'<div class="sw"><i style="background:{getattr(T, n)}"></i><b>{n}</b><code>{getattr(T, n)}</code></div>'
                        for n in names)
        out.append(f'<h3>{title}</h3><div class="swatches">{chips}</div>')
    return ''.join(out)


def contrast_html():
    rows = []
    for fg, fgh, bg, bgh, ratio, target in T.contrast_table():
        ok = 'exempt' if target == 0 else ('pass' if ratio >= target else 'FAIL')
        rows.append(f'<tr><td><i class="dot" style="background:{fgh}"></i>{fg} <code>{fgh}</code></td>'
                    f'<td><i class="dot" style="background:{bgh}"></i>{bg} <code>{bgh}</code></td>'
                    f'<td class="r"><span class="sample" style="color:{fgh};background:{bgh}">Aa</span> {ratio:.2f}:1</td>'
                    f'<td>{target or "-"}</td><td class="{ok}">{ok}</td></tr>')
    return ('<table class="contrast"><thead><tr><th>Foreground</th><th>Background</th><th>Ratio</th>'
            '<th>Target</th><th></th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>')


def status_html(icons):
    items = [('ERROR', 'Error', 'The video could not be opened: the file is damaged.'),
             ('WARNING', 'Warning', 'Sharpening is off for this video: the GPU is too slow at this size.'),
             ('INFO', 'Note', 'Thumbnails are unavailable this session.')]
    out = ''.join(f'<div class="status" style="background:{getattr(T, k + "_SURFACE")}">'
                  f'<img src="{icons[k]}" alt=""><b style="color:{getattr(T, k)}">{w}:</b> '
                  f'<span>{html.escape(text)}</span></div>' for k, w, text in items)
    return out


def toggle(on, disabled=False):
    cls = 'tg on' if on else 'tg'
    return f'<span class="{cls}{" dis" if disabled else ""}"><i></i></span>'


def mock(background, g, panel):
    # The Post-processing page as the player shows it above the fold (docs/local-player-menus.md, Post-processing;
    # the values a local film gets): Fit to this GPU and Your shaders lie below it.
    rows = [('Preset', 'Defaults', None, True),
            ('Deinterlacing', 'Auto · not interlaced', None, True),
            ('Noise reduction', 'Denoise · keeps grain', False, True),
            ('Artifact removal', 'Auto · off for this video', True, True),
            ('Debanding', 'Auto · Deband detail', True, True),
            ('Rescale', 'On · Double → Downscale', True, True),
            ('Motion', 'Off', None, True),
            ('Sharpening', 'Auto · off for this video', True, True),
            ('Dithering', 'Auto · blue noise', None, True)]
    panel_html = ''
    if panel:
        items = []
        for i, (name, value, on, more) in enumerate(rows):
            hover = ' hover' if name == 'Debanding' else ''
            sw = toggle(on) if on is not None else '<span class="tgs"></span>'
            chev = f'<img src="{g["chevron-right"]}" alt="">' if more else '<span class="chs"></span>'
            items.append(f'<div class="row{hover}"><span class="nm">{name}</span><span class="val">{value}</span>{sw}{chev}</div>')
            if name == 'Rescale':
                items.append('<div class="note">Picture 1920×1080 → 3200×1800</div>')
        items.append(f'<div class="row"><img class="lead" src="{g["compare"]}" alt=""><span class="nm">Compare original</span>'
                     f'<span class="val">B</span><span class="tgs"></span><span class="chs"></span></div>')
        panel_html = (f'<div class="panel"><div class="ptitle"><img src="{g["chevron-left"]}" alt="">Post-processing</div>'
                      + ''.join(items) + '</div>')
    bar = (f'<div class="shade"></div><div class="seek"><i class="played"></i><i class="handle"></i></div>'
           f'<div class="bar"><img src="{g["play"]}"><img src="{g["skip-previous"]}" class="dim"><img src="{g["skip-next"]}">'
           f'<img src="{g["volume-high"]}"><span class="vol"><i></i></span><span class="time">0:20 / 0:42</span>'
           f'<span class="grow"></span><img src="{g["information-outline"]}"><img src="{g["closed-caption"]}" class="on">'
           f'<img src="{g["cog"]}"><img src="{g["rectangle-outline"]}"><img src="{g["fullscreen"]}"></div>')
    return f'<div class="screen">{panel_html}{bar}</div>'    # the frame: .screen's background (one copy)


def extension_mock():
    return ('<div class="yt"><div class="ytbar"><i class="ytplayed"></i></div><div class="ytrow">'
            '<span class="ytbtn"></span><span class="ytbtn"></span><span class="grow"></span>'
            f'<span class="ext">{toggle(True)}<span class="extname">Lux Acris</span></span>'
            '<span class="ytbtn"></span><span class="ytbtn"></span></div></div>')


RECOMMENDATION = '''
<p><b>Breakout</b> is the Lux Acris mark.</p>
<ul>
<li><b>Strongest at small sizes.</b> At 16 px it is one yellow wedge on a black tile whose top-right corner is broken off.
Both the shape and the silhouette survive, on light and dark taskbars, in colour and in one colour.</li>
<li><b>A ray through a wall.</b> A ray goes into a wall and comes out, so no explanation is needed.
The broken corner also lets the beam leave the tile, so the icon is not just another rounded square.</li>
<li><b>It stays clear of the marks that matter.</b>
It is not a play triangle or a chevron (Plex), not a cone (VLC), not a yellow tile (PotPlayer) and not a starburst.
It has one beam, not a fan of parallel rays, and no letter.</li>
<li><b>One mark for every launcher.</b> A folder variant (the mark on a folder silhouette with an orange tab) is drawn but not used. Every launcher uses the standard mark.</li>
</ul>
'''

PAGE = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lux Acris logo and design code</title><style>{css}</style></head><body>
<svg width="0" height="0" style="position:absolute">{wm_symbol}</svg>
<header><svg class="wm" viewBox="0 0 {wm_w} {wm_h}"><use href="#wm" width="{wm_w}" height="{wm_h}"/></svg>
<p>The Lux Acris mark, Breakout, and the design code.
The mark follows with real PNG icons, taskbar and Explorer mock-ups, one-colour versions and a wordmark lockup.
After it come why it is the mark, the palette in the player UI, and the measured contrast table.
The wordmark is drawn as outlines, so no font licence applies.
The rules are in <code>design-code.md</code>.</p>
<nav>{toc}<a href="#rec">Why Breakout</a><a href="#mocks">In the player</a><a href="#palette">Palette</a></nav></header>
<main>
{sections}
<section id="rec" class="text"><h2>Why Breakout</h2>{rec}</section>
<section id="mocks" class="text"><h2>The palette in the player</h2>
<p>The mocks below show the palette's tokens on an early layout of the controls over a synthetic frame, the user guide's dusk gradient; the players' layout is design-code 9.
The brand name shows once per screen: in the window title, and on the local player's home page as the lockup.
Rows and statuses use plain plugin names.</p>
<h3>Main screen</h3>{mock_main}
<h3>Post-processing panel</h3>{mock_panel}
<p class="small">In the panel, Debanding is shown hovered with a focus ring.
The yellow switch has an ink knob, and off switches are grey.
Values use secondary text (6.8:1). The seek bar is the beam, orange into yellow, with a yellow handle.
The captions button, which is on, is underlined in yellow.</p>
<h3>Status lines: colour plus icon plus word</h3>{status}
<h3>The browser extension next to YouTube's red</h3>{ext}
<p class="small">The extension's switch on YouTube uses the yellow track and ink knob, never red.
The brand appears once, as the switch label. YouTube's red progress bar stays YouTube's.</p>
</section>
<section id="palette" class="text"><h2>Palette and measured contrast</h2>{swatches}
<h3>WCAG 2.x contrast, computed from <code>luxacris/design_tokens.py</code></h3>{contrast}</section>
</main>
<script>
function fit(im){{var k=+(im.dataset.k||1);im.style.width=(im.naturalWidth*k/(im.classList.contains('zoom')?1:devicePixelRatio))+'px';}}
document.querySelectorAll('img.px,img.zoom').forEach(function(im){{im.complete?fit(im):im.addEventListener('load',function(){{fit(im)}});}});
</script>
</body></html>'''

CSS = '''
:root{--ink:#0f0f10;--paper:#f4f4f6;--card:#ffffff;--muted:#5d5d66;--line:#dedee3;--y:#ffd60a;--o:#ff6b1a}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}
header{background:#0f0f10;color:#f5f5f7;padding:32px max(16px,calc(50% - 560px)) 20px}
header .wm{height:46px;fill:#f5f5f7;display:block;margin-bottom:12px}header p{max-width:820px;color:#c8c8d0}
header code{color:#ffe14d}nav{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:14px}nav a{color:#ffd60a;text-decoration:none}
nav a:hover{text-decoration:underline}
main{max-width:1120px;margin:0 auto;padding:0 16px 64px}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:24px;margin-top:24px}
h2{margin:0 0 4px;font:600 26px/1.2 "Segoe UI Variable Display","Segoe UI",sans-serif}
h3{font:600 15px/1.3 "Segoe UI Variable Text","Segoe UI",sans-serif;margin:22px 0 8px;color:#33333a}
.why{margin:6px 0 16px;color:var(--muted);max-width:820px}
.hero{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.card{border-radius:12px;padding:14px;display:flex;flex-direction:column;align-items:center;gap:8px}
.card svg{width:100%;max-width:150px;height:auto}.card.big svg{max-width:190px}.card span{font-size:12px}
.dark{background:#1c1c1e;color:#c8c8d0}.light{background:#f0f0f2;color:#5d5d66;border:1px solid var(--line)}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}.lbl{margin:0 0 4px;font-size:13px;color:var(--muted)}
.strip{display:flex;align-items:flex-end;gap:14px;padding:10px 12px;border-radius:10px;margin-bottom:6px;overflow-x:auto}
figure{margin:0;display:flex;flex-direction:column;align-items:center;gap:4px}figcaption{font-size:11px;color:#8a8a94}
img.zoom{image-rendering:pixelated;image-rendering:crisp-edges}
.big256{display:flex;flex-wrap:wrap;gap:10px}.big256 .strip{margin:0}
.zooms,.inplace{display:flex;flex-wrap:wrap;gap:14px;align-items:flex-end}
.monobox{display:inline-block;padding:6px;border-radius:6px;line-height:0}
.inplace img{border:1px solid var(--line);border-radius:4px}
.lockups{display:flex;flex-wrap:wrap;gap:12px}.lockup{border-radius:12px;padding:22px 26px;flex:1 1 320px}
.lockup svg{width:100%;max-width:420px;height:auto}.lockup.dark{background:#0f0f10}
.text p,.text li{max-width:860px}.small{font-size:13px;color:var(--muted)}
.shot,.screen{width:100%;max-width:1088px;aspect-ratio:16/9;border-radius:8px;display:block}
.screen{position:relative;background-size:100% 100%;overflow:hidden;container-type:inline-size;font-family:"Segoe UI Variable Text","Segoe UI",sans-serif;color:#f5f5f7}
.screen .shade{position:absolute;left:0;right:0;bottom:0;height:18%;background:linear-gradient(rgba(0,0,0,0),rgba(6,6,7,.97) 30%,#060607 40%)}
.screen .seek{position:absolute;left:.94%;right:.94%;bottom:7.4%;height:max(2px,.3cqw);background:#5a5a60}
.screen .played{position:absolute;left:0;top:0;bottom:0;width:47.8%;background:linear-gradient(90deg,#ff6b1a,#ffd60a)}
.screen .handle{position:absolute;left:47.8%;top:50%;width:1cqw;height:1cqw;margin:-.5cqw;border-radius:50%;background:#ffd60a}
.screen .bar{position:absolute;left:1.6%;right:1.2%;bottom:1.4%;height:5.2%;display:flex;align-items:center;gap:1.75cqw}
.screen .bar img{height:1.9cqw}.screen .bar img.dim{opacity:.45}.screen .bar img.on{border-bottom:.25cqw solid #ffd60a;padding-bottom:.1cqw}
.screen .vol{width:5cqw;height:.25cqw;background:#5a5a60;position:relative}.screen .vol i{position:absolute;left:0;top:0;bottom:0;width:70%;background:#f5f5f7}
.screen .time{font-size:1.05cqw}.grow{flex:1}
.screen .panel{position:absolute;left:65.5%;top:18.9%;width:33.6%;height:72.2%;background:#1c1c1f;border-radius:.95cqw;padding:.9cqw 0;font-size:1.1cqw;z-index:2;overflow:hidden}
.screen .ptitle{display:flex;align-items:center;gap:1.4cqw;padding:.8cqw 1.8cqw;font-weight:600;border-bottom:1px solid #333338;margin-bottom:.4cqw}
.screen .ptitle img{height:1.6cqw}
.screen .row{display:flex;align-items:center;gap:1cqw;padding:0 1.6cqw 0 4.8cqw;height:3.35cqw;position:relative}
.screen .row.hover{background:#333338;outline:2px solid #fff;outline-offset:-4px;border-radius:.4cqw}
.screen .row .lead{position:absolute;left:1.8cqw;height:1.7cqw}
.screen .nm{flex:1}.screen .val{color:#a3a3ad;font-size:1.02cqw}
.screen .row>img{height:1.5cqw}.screen .chs{width:1.5cqw}.screen .tgs{width:2.9cqw}
.screen .note{color:#a3a3ad;font-size:.9cqw;padding:0 0 .4cqw 4.9cqw}
.tg{display:inline-block;width:2.9cqw;height:1.6cqw;border-radius:1cqw;background:#5a5a62;position:relative}
.tg i{position:absolute;top:.2cqw;left:.2cqw;width:1.2cqw;height:1.2cqw;border-radius:50%;background:#c8c8d0}
.tg.on{background:#ffd60a}.tg.on i{left:auto;right:.2cqw;background:#0f0f10}
.status{display:flex;align-items:center;gap:10px;padding:10px 14px;border-radius:8px;margin:6px 0;color:#f5f5f7;max-width:760px}
.status img{width:20px;height:20px}
.yt{background:#0f0f0f;border-radius:10px;padding:14px 16px 10px;max-width:760px;container-type:inline-size}
.ytbar{height:4px;background:#ffffff40;position:relative}.ytplayed{position:absolute;left:0;top:0;bottom:0;width:38%;background:#ff0000}
.ytrow{display:flex;align-items:center;gap:14px;margin-top:12px}.ytbtn{width:22px;height:22px;border-radius:5px;background:#ffffff30}
.ext{display:flex;align-items:center;gap:8px;color:#eee;font:600 12px "Segoe UI",sans-serif}.ext .tg{width:36px;height:20px;border-radius:10px}
.ext .tg i{width:14px;height:14px;top:3px;right:3px}
.swatches{display:flex;flex-wrap:wrap;gap:8px}.sw{width:118px;font-size:11px;display:flex;flex-direction:column}
.sw i{height:40px;border-radius:8px;border:1px solid #0001;margin-bottom:4px}.sw code{color:var(--muted)}
table.contrast{border-collapse:collapse;width:100%;font-size:13px}.contrast th,.contrast td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line)}
.contrast .r{white-space:nowrap}.dot{display:inline-block;width:11px;height:11px;border-radius:3px;border:1px solid #0002;margin-right:6px;vertical-align:-1px}
.sample{display:inline-block;padding:0 6px;border-radius:4px;font-weight:600;margin-right:6px}
.pass{color:#137a3a;font-weight:600}.FAIL{color:#b00020;font-weight:700}.exempt{color:#8a8a94}
code{font:12px Consolas,monospace}
@media (max-width:640px){section{padding:16px}.lockup{padding:14px}}
'''

if __name__ == '__main__':
    build()
