# The plugins

One page per plugin, in the order they run. Each page says what ships, what Auto chooses, what the plugin
costs, its limits and its tests, and what it was measured against, losses included.

| Plugin | Page |
|---|---|
| Denoise | [denoise.md](denoise.md) |
| Restore | [restore.md](restore.md) |
| Deband | [deband.md](deband.md); for PC games: [deband-games.md](deband-games.md) |
| Chroma | [chroma.md](chroma.md) |
| Double | [double.md](double.md) |
| Upscale | [upscale.md](upscale.md) |
| Downscale | [downscale.md](downscale.md) |
| Motion | [motion.md](motion.md) |
| Sharpen | [sharpen.md](sharpen.md) |
| Dither | [dither.md](dither.md) |

The header every generated shader carries: [hook-interface.md](hook-interface.md).

## Formats

- **Output:** from 8-bit SDR to 10-bit HDR10 (PQ, BT.2020). The player renders it; no video is passed
  through to the display as a bitstream.
- **Sources:** 8, 10 and 12-bit video. Restore, Deband, Chroma, Double and Denoise take 4:2:0, and all but
  Chroma also 4:2:2 (Restore then works on luma only); they refuse 4:4:4, RGB, packed formats and more than 12 bits, and then stay off with
  the reason. Upscale, Downscale, Motion, Sharpen and Dither work on the output picture, so the source format
  does not apply to them.
- **Precision:** after decoding, the picture is processed in 16-bit floating point; the display gets at
  most 10 bits. 12-bit sources are accepted. Where a page gives 12-bit results, they come from synthetic or
  re-encoded pictures.
- **HLG:** plays as PQ on an HDR output, or as SDR. Its output follows BT.2100 within 0.01 % in luminance
  at 1000 nits, and within 1.13 % at the test display's peak (Direct3D 11, off-screen, Windows HDR off). No plugin's
  picture quality was measured on HLG.
- **Dolby Vision:** the player applies the Dolby Vision layer itself and outputs HDR10 or SDR, since
  Windows has no Dolby Vision signalling. Which profiles each plugin runs on, and where it stays off, is on
  its page.

## How the measurements were made

- **One GPU:** an AMD Radeon RX 9070 XT. Costs on other GPUs differ, and Fit to this GPU measures them on
  yours.
- **Sets:** synthetic test pictures, or fixed sets of scenes from films and series; each page names which.
- **Other players:** madVR and mpv with the settings each page gives (for example madVR at its defaults).
- **Cost:** either by displaced work (how much longer the whole frame takes with the step in the chain)
  or by the step's own pass timers. The two can differ; each page says which it uses.
