# Lux Acris design code

The colours, type, icons and logo rules for both players, the installer and the browser
extension. The UI takes every
colour from [`luxacris/design_tokens.py`](../../luxacris/design_tokens.py), and `tests/test_palette.py` keeps hex
colours out of the UI modules (see [names.md](../dev/names.md)). The brand sheet [`concepts.html`](concepts.html) shows the Breakout mark and everything below in context,
including mock-ups of the player over a synthetic frame. `docs/brand/png` and `docs/brand/svg` hold the Breakout
mark's files and the wordmark alone (`tests/test_shipped_images.py`).

## 1. Palette

Three families: **Ink** (the black base), **Beam yellow** (the accent) and **Breach orange** (the second
brand colour). Status colours are deliberately *not* yellow or orange.

| Ink | Hex | Use |
|---|---|---|
| `INK_950` | `#0a0a0b` | deepest wells |
| `INK_900` | `#0f0f10` | base surface (home page, dialogs), text on yellow |
| `INK_850` | `#151517` | |
| `INK_800` | `#1c1c1f` | raised surface (settings menu, post-processing panel) |
| `INK_700` | `#26262a` | overlay surface (menus and tooltips on panels) |
| `INK_600` | `#333338` | hover, separators |
| `INK_500` | `#5a5a62` | disabled text |
| `INK_400` | `#7a7a84` | control borders (≥ 3:1) |
| `INK_300` | `#a3a3ad` | secondary text |
| `INK_200` | `#c8c8d0` | switch-off knob |
| `INK_100` | `#e6e6ea` | |
| `INK_50` | `#f5f5f7` | primary text |

| Beam yellow | Hex | | Breach orange | Hex |
|---|---|---|---|---|
| `YELLOW_200` | `#fff0a0` | | `ORANGE_300` | `#ff9a5c` |
| `YELLOW_300` | `#ffe14d` (hover) | | **`ORANGE_500`** | **`#ff6b1a`** (brand) |
| **`YELLOW_400`** | **`#ffd60a`** (brand, accent) | | `ORANGE_600` | `#e8550c` |
| `YELLOW_500` | `#f2bd00` (pressed) | | `ORANGE_800` | `#7a2a00` |
| `YELLOW_700` | `#8a6a00` | | | |

**Why these two hues:**
- The yellow is a cool lemon-gold (OKLCH hue 95°), away from Plex's amber `#EBAF00`.
- The orange leans red (hue 43°), away from VLC's `#F48200`–`#FFB900` cone.


**HDR:** Windows maps sRGB UI colours to the SDR white level, so these colours keep their look on an
HDR desktop.
- Neither colour is a pure primary: the yellow is `#ffd60a`, not `#ffff00`. Both sit inside sRGB, and Windows maps
  them into HDR without changing their hue. This has not been checked on a real HDR display.
- Large areas of yellow are avoided. Yellow marks state; it does not fill panels.

## 2. Roles

| Role | Token | Value | Notes |
|---|---|---|---|
| Video background / letterbox | `SURFACE_VIDEO` | `#000000` | |
| Base surface | `SURFACE_BASE` | `#0f0f10` | |
| Raised surface (panels) | `SURFACE_RAISED` | `#1c1c1f` | |
| Overlay (menus, tooltips) | `SURFACE_OVERLAY` | `#26262a` | |
| Row hover | `SURFACE_HOVER` | `#333338` | |
| Separator | `SEPARATOR` | `#333338` | decorative, no contrast target |
| Control border | `BORDER_CONTROL` | `#7a7a84` | inputs, key caps; ≥ 3:1 |
| Text primary | `TEXT_PRIMARY` | `#f5f5f7` | |
| Text secondary | `TEXT_SECONDARY` | `#a3a3ad` | values, captions, hints |
| Text disabled | `TEXT_DISABLED` | `#5a5a62` | exempt from WCAG; never the only cue |
| **Accent** | `ACCENT` | `#ffd60a` | switch on, primary button, slider handle, selected tab, "on" underline |
| Accent hover | `ACCENT_HOVER` | `#ffe14d` | lighter on dark UI |
| Accent pressed | `ACCENT_PRESSED` | `#f2bd00` | |
| Text on accent | `TEXT_ON_ACCENT` | `#0f0f10` | labels on yellow, switch knob |
| Accent text / links | `ACCENT_TEXT` | `#ffd60a` | sparingly |
| Accent, unavailable | `ACCENT_MUTED` | `#605419` | switch "on but unavailable" |
| Selection | `SELECTION` | `#403a1c` | yellow at 16 % over the raised surface |
| Tints | `TINT` (`WHITE`) at `TINT_HOVER` 25, `TINT_TRACK_DISABLED` 30, `TINT_PLAY` 14 / 30 / 46, `TINT_PROGRESS_TRACK` 40, `TINT_LIST_HOVER` 18, `TINT_LIST_SELECTED` 34 | alpha of 255 | a hovered or keyboard-focused flat button and the speed slider's focus; the volume groove with no audio; inside the play ring at rest, hovered, pressed; the unwatched part of a home page entry's line; a home page list row hovered and selected (`design_tokens.rgba`, `rgb`) |
| Shade | `SHADE` (`BLACK`) at `SHADE_SEEK_MARK` 200 | alpha of 255 | the marks on the seek bar (chapters) |
| **Focus ring** | `FOCUS_RING` | `#ffffff` | 2 px, drawn 2 px *outside* the control, so it never sits on yellow; the settings sheet's rows, which touch and are never yellow, draw it just inside; shown for keyboard focus, not after a click |
| Seek bar, played | `SEEK_PLAYED_START` to `SEEK_PLAYED_END` | `#ff6b1a` to `#ffd60a` | the beam; the only UI use of orange |
| Seek bar handle | `SEEK_HANDLE` | `#ffd60a` | |
| Seek bar groove | `SEEK_TRACK` | `#76767e` | on the console |
| Volume slider groove | `VOLUME_TRACK` | `#76767e` | the seek groove's grey |
| Loop marker | `LOOP_MARKER` | `#7cc0ff` | |
| Text subtitles: yellow, light grey | `SUBTITLE_YELLOW`, `SUBTITLE_GREY` | `#ffe600`, `#c8c8c8` | Subtitles ▸ Text style (design 11.29), beside `WHITE`; drawn by mpv over the picture with a black outline, shadow (`SUBTITLE_SHADOW_ALPHA` 0xA0) or box (`SUBTITLE_BOX_ALPHA` 0xB0) |

**Orange in the UI.** Orange appears in the logo and the seek bar's gradient. It is never used for text,
switches or status. That keeps "orange" from meaning "warning".

### Status: hue + icon + word

Status lines sit next to a yellow and orange UI, so errors are rose rather than red, and warnings
leave the amber family altogether. Every status line shows **its icon and a leading word**
("Error:", "Warning:", "Note:"), so meaning never rests on colour alone. This matters for colour-blind users,
and also on HDR, where saturation shifts.

| Status | Text | Surface | Icon (QtAwesome) | OKLCH hue | Distance to brand orange (ΔE OK) |
|---|---|---|---|---|---|
| Error | `ERROR` `#ff5f9e` (rose) | `ERROR_SURFACE` `#3a1222` | `mdi6.alert-octagon` | 359° | 0.150 |
| Warning | `WARNING` `#c2a6ff` (violet) | `WARNING_SURFACE` `#261a40` | `mdi6.alert` | 298° | 0.274 |
| Info | `INFO` `#7cc0ff` (blue) | `INFO_SURFACE` `#0f2638` | `mdi6.information-outline` | 248° | 0.317 |
| Success | `SUCCESS` `#5fdc93` (green) | `SUCCESS_SURFACE` `#0f2a1c` | `mdi6.check-circle-outline` | 155° | 0.309 |

- **Error** is rose. It is still read as "red", but it is pushed toward magenta (hue 359° against orange's 43°).
- **Warning** is violet rather than amber, because amber now belongs to the brand. It is for real
  cautions: something will not work as chosen, or may surprise. A purely informational note (why a
  setting does nothing right now) is **Info**: blue, `mdi6.information-outline`, "Note: ".
- `player_ui.MessageLabel` draws the icon by the first line and starts the text with the word.

## 3. Measured contrast

WCAG 2.x contrast ratios, computed by `contrast_table()` in `luxacris/design_tokens.py` from the token values.
`tests/test_design_tokens.py` checks that this table matches the tokens and that every pair meets its target.

**Targets:**
- 4.5:1 for body text.
- 3:1 for large text, UI glyphs, control boundaries and focus rings (WCAG 1.4.3 and 1.4.11).
- Disabled text is exempt and listed for information.

<!-- contrast:start -->
| Foreground | Hex | Background | Hex | Ratio | Target | Result |
|---|---|---|---|---|---|---|
| TEXT_PRIMARY | `#f5f5f7` | SURFACE_VIDEO | `#000000` | 19.29:1 | 4.5 | pass |
| TEXT_PRIMARY | `#f5f5f7` | SURFACE_BASE | `#0f0f10` | 17.60:1 | 4.5 | pass |
| TEXT_PRIMARY | `#f5f5f7` | SURFACE_RAISED | `#1c1c1f` | 15.61:1 | 4.5 | pass |
| TEXT_PRIMARY | `#f5f5f7` | SURFACE_OVERLAY | `#26262a` | 13.84:1 | 4.5 | pass |
| TEXT_PRIMARY | `#f5f5f7` | SELECTION | `#403a1c` | 10.48:1 | 4.5 | pass |
| TEXT_SECONDARY | `#a3a3ad` | SURFACE_BASE | `#0f0f10` | 7.66:1 | 4.5 | pass |
| TEXT_SECONDARY | `#a3a3ad` | SURFACE_RAISED | `#1c1c1f` | 6.80:1 | 4.5 | pass |
| TEXT_SECONDARY | `#a3a3ad` | SURFACE_OVERLAY | `#26262a` | 6.03:1 | 4.5 | pass |
| TEXT_SECONDARY | `#a3a3ad` | SELECTION | `#403a1c` | 4.57:1 | 4.5 | pass |
| TEXT_DISABLED | `#5a5a62` | SURFACE_RAISED | `#1c1c1f` | 2.49:1 | - | exempt |
| TEXT_ON_ACCENT | `#0f0f10` | ACCENT | `#ffd60a` | 13.57:1 | 4.5 | pass |
| TEXT_ON_ACCENT | `#0f0f10` | ACCENT_HOVER | `#ffe14d` | 14.71:1 | 4.5 | pass |
| TEXT_ON_ACCENT | `#0f0f10` | ACCENT_PRESSED | `#f2bd00` | 11.00:1 | 4.5 | pass |
| ACCENT_TEXT | `#ffd60a` | SURFACE_BASE | `#0f0f10` | 13.57:1 | 4.5 | pass |
| ACCENT_TEXT | `#ffd60a` | SURFACE_RAISED | `#1c1c1f` | 12.04:1 | 4.5 | pass |
| ACCENT_TEXT | `#ffd60a` | SURFACE_OVERLAY | `#26262a` | 10.68:1 | 4.5 | pass |
| ACCENT | `#ffd60a` | SURFACE_RAISED | `#1c1c1f` | 12.04:1 | 3.0 | pass |
| ACCENT | `#ffd60a` | SURFACE_VIDEO | `#000000` | 14.88:1 | 3.0 | pass |
| SEEK_PLAYED_START | `#ff6b1a` | SURFACE_VIDEO | `#000000` | 7.37:1 | 3.0 | pass |
| SEEK_TRACK | `#76767e` | SURFACE_VIDEO | `#000000` | 4.66:1 | 3.0 | pass |
| SEEK_PLAYED_END | `#ffd60a` | SEEK_TRACK | `#76767e` | 3.19:1 | 3.0 | pass |
| SEEK_HANDLE | `#ffd60a` | SEEK_TRACK | `#76767e` | 3.19:1 | 3.0 | pass |
| SEEK_PLAYED_START | `#ff6b1a` | SEEK_TRACK | `#76767e` | 1.58:1 | - | exempt |
| SWITCH_TRACK_OFF | `#6a6a72` | SURFACE_RAISED | `#1c1c1f` | 3.17:1 | 3.0 | pass |
| SWITCH_TRACK_OFF | `#6a6a72` | SURFACE_BASE | `#0f0f10` | 3.57:1 | 3.0 | pass |
| SWITCH_KNOB_OFF | `#c8c8d0` | SWITCH_TRACK_OFF | `#6a6a72` | 3.22:1 | 3.0 | pass |
| BORDER_CONTROL | `#7a7a84` | SURFACE_BASE | `#0f0f10` | 4.51:1 | 3.0 | pass |
| BORDER_CONTROL | `#7a7a84` | SURFACE_RAISED | `#1c1c1f` | 4.00:1 | 3.0 | pass |
| FOCUS_RING | `#ffffff` | SURFACE_BASE | `#0f0f10` | 19.16:1 | 3.0 | pass |
| FOCUS_RING | `#ffffff` | SURFACE_RAISED | `#1c1c1f` | 17.00:1 | 3.0 | pass |
| FOCUS_RING | `#ffffff` | SURFACE_OVERLAY | `#26262a` | 15.07:1 | 3.0 | pass |
| ERROR | `#ff5f9e` | SURFACE_RAISED | `#1c1c1f` | 5.98:1 | 4.5 | pass |
| ERROR | `#ff5f9e` | ERROR_SURFACE | `#3a1222` | 5.73:1 | 4.5 | pass |
| TEXT_PRIMARY | `#f5f5f7` | ERROR_SURFACE | `#3a1222` | 14.96:1 | 4.5 | pass |
| WARNING | `#c2a6ff` | SURFACE_RAISED | `#1c1c1f` | 8.25:1 | 4.5 | pass |
| WARNING | `#c2a6ff` | SURFACE_BASE | `#0f0f10` | 9.30:1 | 4.5 | pass |
| WARNING | `#c2a6ff` | WARNING_SURFACE | `#261a40` | 7.81:1 | 4.5 | pass |
| INFO | `#7cc0ff` | SURFACE_RAISED | `#1c1c1f` | 8.78:1 | 4.5 | pass |
| INFO | `#7cc0ff` | INFO_SURFACE | `#0f2638` | 8.00:1 | 4.5 | pass |
| SUCCESS | `#5fdc93` | SURFACE_RAISED | `#1c1c1f` | 9.83:1 | 4.5 | pass |
| SUCCESS | `#5fdc93` | SUCCESS_SURFACE | `#0f2a1c` | 8.88:1 | 4.5 | pass |
| LOOP_MARKER | `#7cc0ff` | SURFACE_VIDEO | `#000000` | 10.84:1 | 3.0 | pass |
| TEXT_PRIMARY | `#f5f5f7` | CONSOLE_LIGHTEST | `#272727` | 13.72:1 | 4.5 | pass |
| TEXT_SECONDARY | `#a3a3ad` | CONSOLE_LIGHTEST | `#272727` | 5.98:1 | 4.5 | pass |
| ACCENT | `#ffd60a` | CONSOLE_LIGHTEST | `#272727` | 10.58:1 | 3.0 | pass |
| SEEK_TRACK | `#76767e` | CONSOLE_LIGHTEST | `#272727` | 3.32:1 | 3.0 | pass |
| SEEK_HANDLE | `#ffd60a` | CONSOLE_LIGHTEST | `#272727` | 10.58:1 | 3.0 | pass |
| VOLUME_TRACK | `#76767e` | CONSOLE_LIGHTEST | `#272727` | 3.32:1 | 3.0 | pass |
| VOLUME_TRACK | `#76767e` | SURFACE_BASE | `#0f0f10` | 4.25:1 | 3.0 | pass |
| TEXT_PRIMARY | `#f5f5f7` | VOLUME_TRACK | `#76767e` | 4.14:1 | 3.0 | pass |
| SEEK_TRACK | `#76767e` | SURFACE_BASE | `#0f0f10` | 4.25:1 | 3.0 | pass |
| ACCENT | `#ffd60a` | SEEK_TRACK | `#76767e` | 3.19:1 | 3.0 | pass |
<!-- contrast:end -->

**Result:** every text pair passes 4.5:1, and every glyph, boundary and focus pair passes 3:1.
- The tightest pair is secondary text on a selected row, at 4.57:1. Do not darken `TEXT_SECONDARY`
  or lighten `SELECTION` without re-running the test.
- Yellow next to orange is only 2.0:1, so the two must never be the only way to tell two states apart.
  They are not used that way: orange is decoration only.
- Text over video depends on the picture. Controls over video sit on the console's ink surface
  (`SURFACE_BASE` at `CONSOLE_ALPHA` 230, 90 %, section 9). It is at its lightest over a white picture,
  `CONSOLE_LIGHTEST` `#272727`, and every console pair is measured against that, whatever the picture.
- The seek groove is the tightest boundary: `SEEK_TRACK` on the lightest console at 3.32:1, and the
  yellow end of the beam on the groove at 3.19:1.
- The volume slider's groove, `VOLUME_TRACK`, is the seek groove's grey (3.32:1 on the lightest
  console); its filled part and handle are `TEXT_PRIMARY`, 4.14:1 on the groove.

## 4. Typography

Windows 11's variable system font.

| Role | Family | Size / line | Weight | Used for |
|---|---|---|---|---|
| Caption | Segoe UI Variable Text | 12 / 16 px | 400 | section headings in menus, notes, folder lines in Continue watching |
| Body | Segoe UI Variable Text | 14 / 20 px | 400 | menu rows, values (13 px allowed for values) |
| Body strong | Segoe UI Variable Text | 14 / 20 px | 600 | panel titles, primary buttons, file names in Continue watching and Up next |
| Subtitle | Segoe UI Variable Display | 20 / 28 px | 600 | dialogs, home page headings |
| Title | Segoe UI Variable Display | 28 / 36 px | 600 | home page title, installer |

- **Fallback:** `Segoe UI`. Tokens: `FONT_FAMILY`, `FONT_FAMILY_DISPLAY`, `FONT_FALLBACK`, `TYPE_*`.
- **Numbers:** time and frame counters, delays, counts, minutes left and other readings that change while
  shown use tabular figures (OpenType `tnum`) so their digits hold their width. In the players' menus every
  value, heading, note and slider value takes them; in the extension, the menu's text and the seek preview's time.
- **The wordmark is not set in a font.** It is custom outlines (section 6). Never retype "Lux Acris" in
  Segoe UI as a logo.

## 5. Icons

- **Glyph set:** Material Design Icons via QtAwesome (`mdi6.*`). Licence: Pictogrammers Free
  License (see `edge-extension/icons/LICENSE.txt`). Use the filled style. Use outline variants only where MDI
  pairs them (`information-outline`, `rectangle-outline`).
- **Grid:** glyphs sit on MDI's 24 px grid, which has a 2 px stroke weight and about 2 px padding. Draw them at
  **24 px in the player bar, 20 px in menus and 16 px inline**. Do not use in-between sizes, because they blur.
  Tokens: `ICON_SIZES`.
- **Hit area:** at least 40 × 40 px around a 24 px glyph (`ICON_TOUCH_TARGET`).
- **Menus: one icon rule per page** (the local player, `local_ui.icon_rule`). A page's icon column
  follows one rule: every row has a glyph (the blocks' pages but Post-processing, the block list,
  the playlist, Size and position), or no row has one (Post-processing, whose switches say the state;
  the switch and step pages), or only the choices have a mark, the tick of the one in effect (every
  other page). The back row's chevron is navigation, not an icon. Rows reuse the player's glyphs where
  one fits (`dolby`, `skip-next`, `play`, `file-video-outline`, `subtitles-outline`); eight are new, from the same bundled mdi6 set
  (`monitor-shimmer`, `shuffle-variant`, `folder-arrow-right-outline`, `lock-outline`, `format-vertical-align-top`, `arrow-collapse-down`,
  and Processed copy's `chip` and `close`); `closed-caption` is the captions button's alone, and a block's Track row has its
  block button's glyph. Which page has which rule: [local-player-menus.md](../local-player-menus.md#icons).
- **Colour:**
  - Default is `TEXT_PRIMARY`.
  - Inactive is `TEXT_SECONDARY`, and disabled is about 45 % opacity.
  - An "on" control-bar button is underlined in `ACCENT`, 3 px (`player_ui.ON_STYLE`).
  - Glyphs never turn yellow on their own. Yellow is for the state mark, not the glyph.
- **Status icons:** always paired with their status colour and word (section 2).
- **On video:** glyphs sit on the console's ink surface (section 9). No drop shadows.

## 6. Logo usage

**Parts:**
- The **mark** is the Breakout tile (`docs/brand/tools/concepts.py`).
- The **wordmark** "Lux Acris" is custom outlines, so no font licence applies. It is drawn letter by
  letter as monoline strokes on one grid (`docs/brand/tools/wordmark.py`: cap height 80 units, x-height
  56, stroke 12, flat-cut stroke ends, circular bowls) and outlined; the name has no descenders. Two
  words with a clear word space, never one; the i keeps its round dot and the c its open aperture,
  so the name never reads as *Akris* or *Acrys*.
- The **lockup** is the mark plus the wordmark (`brand.LOCKUP_RATIO`, the lockup's width over its
  height). Files are in `docs/brand/svg/`, made by `docs/brand/tools/build_brand.py`;
  `luxacris/assets/breakout-lockup-dark.svg` is its dark lockup made flat for Qt (`brand.flat_lockup`).

**Clear space:** keep at least 25 % of the mark's height clear on every side (`LOGO_CLEAR_SPACE`). The lockup's
gap between mark and wordmark is 27 % of the mark's height.

**Minimum sizes:**
- Mark: 16 px, but only with the hinted 16 px drawing. Never scale the 256 px drawing down to 16.
- Lockup: 20 px tall on screen (`LOGO_MIN_LOCKUP_PX`). At that size the word space is the
  wordmark's one gap of 2 px or more (`tests/test_brand.py`).
- Below 20 px, use the mark alone.

**Hinted sizes:**
- 16, 24 and 32 px each have their own drawing, snapped to whole pixels; 16 and 24 px drop the details. 48 and 256 use the
  full drawing.
- Every ICO (both launchers, `luxacris-core.exe`, the setup program, and `luxacris/assets/breakout.ico` for
  runs from source) holds 16, 20, 24, 32, 40, 48, 64, 96, 128 and 256 px (`brand.ICON_SIZES`), as
  `scripts/app_icon.py` draws them: Windows' small, taskbar, Start and Explorer sizes at 100-250 % scale.
- 20 px is rendered from the 24 px drawing; 40 px and up from the full drawing.

**Colour versions:**
- Full colour works on both light and dark. The near-black tile has a 1 px `#3c3c43` rim, so it still shows on a
  dark taskbar.
- One-colour ink (`#0f0f10`) is for light grounds, and one-colour white for dark grounds. Use these when only
  one colour is possible, such as prints or embossing.
- Never recolour the mark: no red, no yellow tile and no gradients beyond the drawing's own.

**One icon for every launcher**:
- The player (`LuxAcris-Browser.exe`), the local-files player (`LuxAcris.exe`, also the icon of opened video files),
  the core both run in (`luxacris-core.exe`), the setup program, the uninstall entry, both windows, their
  taskbar buttons (also when run from source) and the extension use the standard mark on its rounded tile.
- The folder variant (`breakout-local*.svg`) stays in the brand sheet only; it is never shipped.
  `tests/test_brand.py` checks that.

### Once per screen

The brand appears at most once on any screen. The rule, the full list of where the brand may and
must not appear, and the old names that appear nowhere are
owned by [dev/names.md](../dev/names.md#brand-rules).

## 7. The browser extension on YouTube

The overlay sits inside YouTube's own player, next to YouTube's red (`#ff0000` progress bar, red buttons).

- **Switch:** a yellow track (`EXT_SWITCH_ON`) with an ink knob (`EXT_SWITCH_KNOB_ON`), never red.
  Red would read as part of YouTube; yellow tells the user this control belongs to the player, not to
  YouTube.
- **Leave YouTube's red alone:** the extension does not restyle YouTube's progress bar or buttons. When video
  is attached, the extension's own timeline uses the beam gradient and yellow handle (section 2), not red.
- **Menus:** the extension's menu keeps YouTube's dark translucent panel
  (`EXT_MENU_SURFACE` `rgba(20,20,22,.94)`), so it does not look foreign. Inside it, rows follow this code:
  bare plugin names, secondary values and yellow switches.
- **Brand:** once, as the switch label or tooltip. The toolbar icon is the chosen mark. The popup heading
  uses the wordmark at most once.
- **Type:** YouTube's player uses Roboto/Arial. The overlay keeps the inherited font for size parity and only
  changes colour.

## 8. Applied

Where the code follows this design code:
1. The hard-coded colours in `luxacris/*.py` are `design_tokens` names (`tests/test_palette.py`).
2. `scripts/app_icon.py` renders the Breakout SVGs (`luxacris/assets`) with QtSvg at every ICO size.
3. The extension's switch, timeline, menu surface and icons follow section 7. The installer uses the
   icon for the setup program and the uninstall entry, and wizard images made from the mark at each
   scale Inno Setup picks from (`scripts/app_icon.py --wizard`).

## 9. Player layout

The desktop players' own layout. Both players share it (`player_ui.Controls` and `SettingsMenu`).

**The console** (`Controls`), docked along the bottom of the picture, full width, `HEIGHT` 88 px:
- A solid surface: `SURFACE_BASE` at 90 % with a 1 px `SEPARATOR` hairline on top, never a gradient.
  88 px fits inside the black bars of a 2.39:1 film in any 16:9 window from 1280×720 up (92 px and
  more), so on a scope film the console covers no picture.
- **Row 1, the beam:** the elapsed time, the seek bar, the duration. The clocks use tabular figures
  (section 4) at Body size: the elapsed one in `TEXT_PRIMARY`, the duration in `TEXT_SECONDARY`. The
  seek bar's whole 28 px row is its hit area.
- **Row 2, three clusters:** the sound on the left, the transport in the centre with play/pause on
  the console's centre line, the window's tools on the right. Which control sits where belongs to
  [local-player-menus.md](../local-player-menus.md#control-bar) ("Control bar").
- Both clocks are as wide as the file's duration in tabular figures, so the seek bar never moves as
  the elapsed time grows.
- **Play/pause** is the largest target: a 52 px circle with a 2 px `TEXT_PRIMARY` ring around the 24 px
  glyph, centred, near where the pointer rests. Never yellow: yellow marks state.
- Every other button is a 48 px target around a 24 px glyph; the local player's right-hand buttons are
  40 px wide (`ICON_TOUCH_TARGET`) so a half-screen window keeps them all. An "on" button keeps the 3 px `ACCENT`
  underline (section 5). Theater shows `window-restore` while the window is
  maximised, else `window-maximize` (in full screen too: there it goes to the maximised window). Captions
  (on/off) show `closed-caption`; the local player's Subtitles menu button shows `subtitles-outline`.
- **Narrow windows:** play/pause stays on the centre line. When the bar is too narrow for both side
  clusters, the lowest-priority button, Playback info, gives way first (the local player below
  1072 px; I and the right-click menu still open it), then the local player's Processed copy button
  (below 992 px), then its six playback menu buttons fold into one overflow button (below 912 px). A
  half-screen 960 px window keeps those six.

**The settings sheet** (`SettingsMenu`): the menu (the YouTube player's gear menu, the local player's
blocks) is a sheet docked flush to the picture's right edge. It is square, `SURFACE_RAISED`, with a 1 px `SEPARATOR` on its inner edge. It reaches from the
status band down to the console's top edge (on the local player's home page, to the bottom of the
page); a page longer than that scrolls inside it, and the sheet widens by the scroll bar so its
rows keep their width. Its rows are 48 px tall (`player_ui.ROW`); Post-processing's are 44 px (`POST_ROW`), so
that page fits a 1536×864 window. While rows lie below the sheet's edge, the last 32 px of the scrolling rows
fade into `SURFACE_RAISED` above a 16 px `chevron-down` in `TEXT_SECONDARY` (`player_ui.FoldCue`, both
desktop players' sheets); at the end of the page it is gone. A row reached with the arrows or Tab is
scrolled clear of it. Rows pinned under the scrolling rows (Compare original on Post-processing)
follow the last row while the page fits and stay at the sheet's bottom edge once it scrolls. The
sheet is 430 px wide (at 1×) in both desktop players and a whole number of device pixels wide, so it
ends on the picture's edge at any scale. A row's title and its value share the row
(`player_ui.TitleValue`): the title stays whole on one line where it can, the value, right-aligned,
taking the rest, on a second line where one does not hold it; else the title takes a second line too.
A text on two lines takes the most even split that fits (the longer line as short as it can be), and
lines never break before ` · ` or ` → `. No title, value, note or heading the menus say is cut at
100 % or 150 % (`tests/test_player_layout.py`); in a row too narrow for both on two lines the title keeps 128 px
(at 1×) and the rest ends in …, its row's hover showing it whole. The rows, their order and their values belong to the
menus ([local-player-menus.md](../local-player-menus.md)); this section owns only how they are shown.

**The status band** (`player_ui.status_band`): the top of the picture stays clear of all chrome, 88 px
per 720 px of picture height (mpv's OSD margin and two lines at `--osd-font-size=28`; mpv scales its
OSD with the window). mpv draws its messages there: the status lines ("Preparing … for this GPU"),
Compare and the first lines of the I overlay.

**Up next** (local player, and the YouTube player's own window for a page's playlist; `player_ui.UpNextCard`): a card on the raised surface (`SURFACE_RAISED`, a
1 px `SEPARATOR` border, 8 px corners), 300 px wide at the picture's bottom left, 16 px from its edge
and above the console's place: a caption (`Up next in 5 s`, secondary text), the file's name (body,
strong) and two buttons, Play now (the accent, primary) and Cancel (plain). It shows only while the
player is the active window, as the console.

**Scale:** the layout is in logical pixels, so Windows' display scaling (100 % to 250 % and beyond)
scales it whole. In a window that is all: the scaling is set for the distance the screen is used
from. In full screen the screen is watched as a whole, often from a couch, so the console and the
sheet keep the share of its height they have at 1080p and 150 % (`player_ui.ui_scale`): every size
above times the screen's logical height / 720 or width / 1280, whichever is less, from 1 to 3 (a
portrait or 4:3 screen is held by its width, so nothing leaves it). At 4K that is 2 at 150 %, 1.2 at
250 % and 3 at 100 % (a 264 px console, as at 1080p and 150 %). `tests/test_player_layout.py`
checks the layout at 1× and 2.5× in 1080p and 4K windows, in 4:3 and 21:9 windows, at the 640 px
minimum and at a full-screen size.

**Home page** (local player): the primary button has the 8 px corners of the other surfaces, not a
pill; "Continue watching" is a Subtitle heading (section 4).
