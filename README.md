# Lux Acris

A free, open-source video player for Windows 10 and 11 (x64). Play local files and
YouTube videos with GPU upscaling, debanding and HDR tone mapping.

**[Download Setup 1.2.0](https://github.com/luxacris/luxacris/releases/download/v1.2.0/LuxAcris-Setup-1.2.0-x64.exe)** ·
[Installation and browser add-on](docs/user-guide/install.md) ·
[User guide](docs/user-guide.md) · [Compatibility](COMPATIBILITY.md) · [Privacy](PRIVACY.md)

By default, the player aims to keep the picture faithful to the master.
Auto chooses which steps to run for each video.
The [picture plugins](docs/plugins/README.md) were measured against madVR, mpv, FFmpeg and other
options. Each plugin’s page gives the results, losses included.

The two players look and work alike.

- The **local player** opens films, series folders, Blu-ray and DVD folders or images, playlists and
  web streams. It remembers where you stopped.
- The **browser player** uses an add-on. Play YouTube videos without leaving the page,
  or move them to a second screen. The add-on works with Edge, Chrome and Firefox 140 or later.
  Edge and Chrome can also process supported SDR videos on other sites.

[![More detail from low-resolution video: the same crop with usual scaling, with Double Max and in the 4K original](docs/deck/slides/double.png)](https://github.com/luxacris/luxacris/blob/main/docs/deck/lux-acris.pdf)

[![Smooth skies instead of steps: a low-bitrate encode, the same with Deband, and the original](docs/deck/slides/deband.png)](https://github.com/luxacris/luxacris/blob/main/docs/deck/lux-acris.pdf)

[![HDR as it was mastered: as mastered, scene by scene, your room](docs/deck/slides/hdr.png)](https://github.com/luxacris/luxacris/blob/main/docs/deck/lux-acris.pdf)

Three of ten slides; the rest are in [the deck](https://github.com/luxacris/luxacris/blob/main/docs/deck/lux-acris.pdf) (PDF). Film pictures:
Tears of Steel (CC) Blender Foundation | mango.blender.org, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/),
cropped, scaled and processed as each slide says.

![The local player with its Post-processing menu](docs/user-guide/post-processing.png)

## Picture, HDR and sound

Lux Acris processes video from 8-bit SDR to 10-bit HDR10, and accepts 12-bit sources. In our measurements:

- Restore removes compression artifacts better than madVR's artifact removal, at a fraction of its GPU cost.
- Double Max beats madVR's NGU and FSRCNNX on every content type we measured (GPUs with matrix cores);
  Double Movie matches them on live action.

On a UHD remux, Restore and Sharpen stay off in Auto. Deband does too from a video bitrate of about
40 Mb/s (HEVC at 24 fps) or with Dolby Vision profile 7, and then the picture is the master's.

How each was measured, wins and losses included: [docs/plugins/](docs/plugins/README.md).

- **Faithful to the source.** For your own files the defaults change only what needs it: they
  remove what compression added, Sharpen's Auto sharpens by the source's quality and enlargement, and Denoise, Expand
  to HDR and Wider colours stay off until you turn them on. Motion starts on Auto. On YouTube it removes judder where the display shows the video's frames for uneven times.
  For local files it also checks whether the display has a mode that fits the video. **Compare original** (B) shows the original at once.
  [Picture settings](docs/user-guide.md#picture-settings)
- **HDR.** Play HDR10 and HLG videos in HDR on an HDR display, or tone-map them for an SDR screen.
  This works for local files and YouTube in the desktop players. On other sites the extension leaves HDR video
  unprocessed. [Other HDR formats and limits](docs/user-guide.md#hdr-and-tone-mapping)
  In both desktop players, **Turn on Windows HDR for HDR video** (on by default) turns Windows HDR on when an
  HDR video starts, on a display with HDR (Windows 11 24H2 or later), and off again when it ends.
  HDR you turned on yourself stays on.
- **SDR video in HDR.** With Windows HDR on, SDR video is shown as SDR, at the brightness Windows uses
  for it. **Expand to HDR** (off by default) stretches its highlights toward a peak. This effect changes
  the original picture.
- **Refresh rate.** In the local player, **Match the display to the video** (**Video ▸ Refresh rate**, on by
  default) switches the display to the video's rate (or a whole multiple of it where the display has no such
  mode) while it plays full screen, for example 24 Hz for 24p film, so no frame is held longer
  than another; the desktop rate comes back when you leave full screen, close the file or quit. Many TVs also treat a 24 Hz signal as film, with their film
  picture settings (on some, Filmmaker Mode), and 60 Hz as a PC's; this depends on the TV. A rate the
  display does not offer, or one at which HDR turns off, is not used.
- **Sound.** In the local player, **Passthrough (HDMI)** sends supported audio formats to your receiver unchanged.
  **Encode to Dolby Digital** turns multichannel sound into Dolby Digital for a TV that mishandles multichannel
  PCM (stereo stays PCM). **Speaker layout** is Windows speaker setup, Everything the device accepts, Stereo,
  5.1 surround or 7.1 surround. **Night mode** (Light, Strong) evens out
  loud and quiet passages, and leaves a bitstream to the receiver's own. Passthrough, encoding and
  Night mode are off by default. [Subtitles and audio](docs/user-guide.md#subtitles-and-audio)

## The plugins

The picture processing is a chain of plugins, listed here in the order they run. The Post-processing
menu turns each one on or off, and **Auto** chooses per video.

| Plugin | What it does |
|---|---|
| [Denoise](docs/plugins/denoise.md) | Reduces video noise and film grain, in two levels: one keeps the grain, one removes it. Off by default |
| [Restore](docs/plugins/restore.md) | Removes blocking, ringing and mosquito noise from compressed video |
| [Deband](docs/plugins/deband.md) | Smooths banding in gradients such as skies and dark walls |
| [Chroma](docs/plugins/chroma.md) | Brings the colour of 4:2:0 video, which is most video, to full resolution, keeping more colour detail at edges |
| [Double](docs/plugins/double.md) | Doubles the picture's size with a learned model, for large enlargements |
| [Upscale](docs/plugins/upscale.md) | Enlarges the picture by any amount, keeping detail with few halos |
| [Downscale](docs/plugins/downscale.md) | Shrinks the picture when it is shown smaller than its size |
| [Motion](docs/plugins/motion.md) | Adds pictures between frames when the display is faster than the video. Auto by default. On YouTube it removes judder where frames would show for uneven times at the current refresh rate. For local files it does so where the display also lacks a mode that fits the video |
| [Sharpen](docs/plugins/sharpen.md) | Sharpens edges and detail at the screen's resolution, and leaves flat areas and grain alone |
| [Dither](docs/plugins/dither.md) | Reduces the finished picture to the display's bit depth without banding |

**Compare** (press B) shows the original picture at once. When your graphics card cannot keep up,
**Fit to this GPU** gives up steps until the frame fits (as shipped, those that lose the least quality
first), and says which. Where the card has room to spare (with matrix cores, on mains power), it doubles
with Double Max in place of Double Movie.

## System requirements

- Windows 10 or 11, 64-bit (x64).
- A graphics card and driver that run Vulkan or Direct3D 11. The heavier plugins need a fast card;
  on a slower one, Fit to this GPU turns steps down. Tested graphics cards and browsers:
  [COMPATIBILITY.md](COMPATIBILITY.md).
- For the browser extension: Microsoft Edge, Google Chrome or Firefox 140 or later.
- To open YouTube and other supported video pages in the desktop player, you need yt-dlp,
  a separate open-source program. YouTube also needs Deno, another one. You can use your own
  copies or let the player download them when you ask.

## Install

1. Download [Setup](https://github.com/luxacris/luxacris/releases/download/v1.2.0/LuxAcris-Setup-1.2.0-x64.exe)
   and run it. It installs for your Windows user and needs no administrator rights. Choose the browser
   connections you want. All files and checksums are in the
   [latest release](https://github.com/luxacris/luxacris/releases/latest).
2. For the [browser add-on](docs/user-guide/install.md#add-the-browser-extension), open **Browser setup**.
   Edge and Chrome use Developer mode. Firefox uses the signed `.xpi` named in the guide.
   For YouTube, download yt-dlp and Deno from Browser setup or use your own copies.
3. Start **Lux Acris** or **Lux Acris for the browser** from the Start menu.

The [installation page](docs/user-guide/install.md) covers updates, uninstalling and running from
source.

## Using it

The [user guide](docs/user-guide.md) covers both players, the menus, the picture settings, the
browser extension and every keyboard shortcut. When something goes wrong, see
[Diagnostics and troubleshooting](docs/user-guide/troubleshooting.md).

## Privacy

Nothing is sent to us: there is no account, no server and no telemetry. The network is used for the
videos you open, for the downloads of yt-dlp and Deno you ask for, for a weekly update check of
those downloads in the browser player, and for a daily check of GitHub's latest release, which
notifies of a new release and never installs it. Both checks are on by default and can be turned
off. The details, call by call: [PRIVACY.md](PRIVACY.md).

## Shaders for other players

Each release has a shader pack for other mpv players: every plugin but Motion, with a sample
`mpv.conf` that picks the shaders for each video. How to use it, and what stays in the players:
[docs/user-guide/shader-pack.md](docs/user-guide/shader-pack.md). Restore and Deband can also be
generated for one video format; the commands are on the [Restore](docs/plugins/restore.md#code) and
[Deband](docs/plugins/deband.md#code) pages.

## Development

- Tests: `.venv\Scripts\python.exe -m pytest -q` and `node --test tests/extension.test.cjs`. The
  other test tiers: [docs/dev/testing.md](docs/dev/testing.md).
- How the code is laid out: [docs/dev/architecture.md](docs/dev/architecture.md).
- Where each kind of document lives: [docs/README.md](docs/README.md).
- Third-party components and their licences: [docs/dev/third-party.md](docs/dev/third-party.md).

## Contact

The project lives at [github.com/luxacris/luxacris](https://github.com/luxacris/luxacris). Questions,
bug reports and ideas: [GitHub issues](https://github.com/luxacris/luxacris/issues). How to report a
bug with the diagnostics, and why pull requests are not accepted: [CONTRIBUTING.md](CONTRIBUTING.md).
Security problems are reported privately: [SECURITY.md](SECURITY.md). What may come next:
[ROADMAP.md](ROADMAP.md); what each version contains: [CHANGELOG.md](CHANGELOG.md).

## Licence

Lux Acris is licensed under the [GNU General Public License, version 3 or later](LICENSE) (GPL-3.0-or-later), matching the GPL builds of mpv and FFmpeg it bundles; the program as built is distributed under version 3 of the GPL, because six of its plugins (below) are GPL-3.0-only. Copyright 2026 The Lux Acris authors.

- **Restore, Double, Sharpen and Dither** are licensed under the [Apache License, Version 2.0](LICENSES/Apache-2.0.txt): their generator modules, trained weights, the helpers they share, the browser versions of Restore, Double and Sharpen, and every shader they generate (but Restore's form after a Dolby Vision enhancement layer, GPL-3.0-only), so you can regenerate the shaders and use them in other mpv or libplacebo setups that support them (each plugin's page says what it needs). [NOTICE](NOTICE) lists the paths. They import no GPL code (`tests/test_licence.py`).
- **Deband, Downscale, Motion, Upscale, Denoise and Chroma**, with the shaders they generate and Deband's browser and games versions, are licensed under the GNU General Public License, version 3 only ([LICENSES/GPL-3.0-only.txt](LICENSES/GPL-3.0-only.txt)) (GPL-3.0-only), and so is `luxacris/shader_forms.py`, the forms of a plugin's shader file for another hook stage. The games version's `games/reshade/addon.cs` also holds parts of ReShade's add-on headers, under [BSD-3-Clause](LICENSES/BSD-3-Clause.txt) OR [MIT](LICENSES/MIT.txt) (Copyright (C) 2021 Patrick Mours; Copyright (C) 2014-2026 Omar Cornut).
- **The documentation** (the Markdown pages, the pictures in `docs/` and the website in `site/`, apart from the brand marks) is licensed under the [Creative Commons Attribution 4.0 International licence](LICENSES/CC-BY-4.0.txt) (CC-BY-4.0). Code examples in the documentation are also available under the licence of the code they come from.
- **The Lux Acris logo, wordmark and lockup** (the drawn marks) are trademarks of the Lux Acris authors and are not under an open licence (not the GPL, the Apache License or CC BY): you may copy them unmodified as part of Lux Acris or of a modified version of it, which must say clearly that it is not the official Lux Acris and is not endorsed by the Lux Acris authors; any other use needs written permission (write to the address in [NOTICE](NOTICE); [LICENSES/LicenseRef-LuxAcris-Logo.txt](LICENSES/LicenseRef-LuxAcris-Logo.txt)). The plain name "Lux Acris" in text or code is not covered by these terms.

The layout follows [REUSE](https://reuse.software/): each source file names its licence and copyright in its first lines (`SPDX-License-Identifier`), [REUSE.toml](REUSE.toml) gives them for the files that cannot carry them (data, pictures, documentation), and the licence texts are in [LICENSES/](LICENSES/).

Dependencies and downloaded runtimes keep their own licences; an installed copy lists them in `Licenses\THIRD-PARTY-NOTICES.txt`, next to the player's own licence texts. Binaries and Python environments are not in Git.
