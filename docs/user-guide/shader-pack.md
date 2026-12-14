# Lux Acris shaders for other mpv players

The shader pack holds the plugins' shaders for players built on mpv: mpv itself, and the players that
hand their shaders to mpv's `gpu-next` renderer (`glsl-shaders`). It needs no installed player.
Download `LuxAcris-Shader-Pack-<version>.zip` from the
[releases page](https://github.com/luxacris/luxacris/releases), and compare its SHA-256 checksum with
the `.sha256` file published beside it.

## Use it

1. Unzip the pack. Copy its `shaders` folder into mpv's config folder, the folder of your `mpv.conf`
   (on Windows `%APPDATA%\mpv`, on Linux and macOS `~/.config/mpv`).
2. Add the lines of the pack's `mpv.conf` to your `mpv.conf`, or use it as your `mpv.conf`. It
   switches on `vo=gpu-next`, which the shaders need. In a player that embeds mpv and has its own
   video settings, leave out the `vo=gpu-next` line and choose gpu-next in the player's settings.
3. Play a video. mpv's statistics (Shift+I, then 2) list the passes that run.

The sample `mpv.conf` picks the shaders made for each video by its size, bit depth, transfer (SDR,
PQ or HLG), chroma siting and GPU API, one profile per case, for 4:2:0 video at 8 and 10 bits. Other video
plays without them. With it, a video gets:

- **Restore** (detail-preserving) and **Deband** (quality), the choices for clean sources; Deband
  for the sizes its files are made for (below);
- **Chroma**;
- **Double Movie** for 1280x720 and 1920x1080 SDR video, while the window is more than 1.6 times the
  video's size;
- **Upscale** while the picture is enlarged and **Downscale** while it is shrunk: Downscale for SDR video
  with the BT.1886 transfer (mpv's `bt.1886` or `gamma2.4`, what mpv takes for most SDR video), for PQ and
  for HLG. SDR video with another transfer (sRGB, another gamma, linear, a photo, cinema or camera log
  curve such as V-Log or S-Log) gets the same shaders without Downscale, and shrinks with mpv's own scaler.
  The players run Downscale on each of these transfers.

Other sizes, cropped films such as 1920x800 among them, get the profile for other sizes: Chroma,
Upscale and Downscale, and Deband where its files are made for the size, without Denoise, Restore
and Double. Restore's file for such a size
can be made from the source code, with the command on
[Restore's page](https://github.com/luxacris/luxacris/blob/main/docs/plugins/restore.md#code).
A video whose format changes, in a playlist or within the file, gets the profile of its new format.

**Denoise** and **Sharpen** are off, as the players have them for your own files. **Dither** is off
too: the players run it for video up to 30 frames per second on an 8-bit output, and a profile
cannot know the display's bit depth. The first lines of `mpv.conf` say how to turn each on, and how
to choose the compressed presets of Restore and Deband for streamed or low-bitrate video.

Each kind of video has profiles of its own: one for Denoise, Restore and Deband, and one for
Double, Upscale and Downscale. For scaling, mpv picks the profile ending in `-scaling-vulkan` on Vulkan,
`-scaling-d3d11` on Direct3D 11 and `-scaling` elsewhere. SDR video
with a transfer other than BT.1886 gets the profiles ending in `-other-transfers`, without Downscale. Sharpen
and Dither are in `luxacris-output`, the same for every video. mpv runs the shaders in the order
the profiles list them, which is the order of the table below.

The first video of each kind takes a few seconds longer to start while mpv compiles the shaders;
mpv keeps them in its shader cache (`gpu-shader-cache-dir`) for the next start.

## What is in the pack

The plugins in the order they run:

| Plugin | In the pack | Made for |
|---|---|---|
| Denoise | yes | 1280x720, 1920x1080 and 3840x2160 video, its levels `medium` (keeps grain) and `strong` (removes grain) |
| Restore | yes | 1280x720 and 1920x1080 SDR; 3840x2160 SDR and HDR; `detail` and `compressed` |
| Deband | yes | 8 and 10 bits, `quality` and `compressed`; each file for exactly these 20 sizes: 3840x2160, 4096x2160, 3840x2076, 3840x2080, 3840x1920, 3840x1644, 3840x1608, 3840x1606, 3840x1600, 2560x1440, 1920x1080, 1920x1040, 1920x1038, 1920x960, 1920x816, 1920x804, 1920x802, 1920x800, 1280x720, 1280x536 |
| Chroma | yes | every size of 4:2:0 video, each chroma siting (left, top-left, centre), and a form for Double. Use the `-vulkan` files on Vulkan and OpenGL, and the others on Direct3D 11 |
| Double | yes | Double Movie for 1280x720 and 1920x1080 SDR video, each in two files: `-vulkan` for mpv on Vulkan, the other for Direct3D 11 and other APIs |
| Upscale | yes | every size. Use `-vulkan` on Vulkan, `-d3d11` on Direct3D 11 and the unsuffixed file elsewhere |
| Downscale | yes | every size: SDR video with the BT.1886 transfer, PQ and HLG video; other transfers shrink with mpv's own scaler |
| Motion | player only | |
| Sharpen | yes | every size: `low`, `medium`, `high` for an SDR output, for SDR video on a PQ output and for HDR video on a PQ output |
| Dither | yes | an 8-bit or a 10-bit display |

A file made for a size acts only on video of that size, up to 63 pixels wider and higher, and does
nothing on any other (other sizes: see Use it, above). Deband's files are the exception: each acts
on exactly the sizes listed above, at the size the decoder hands the frames over, so a 1440x1080
video gets no Deband, nor does a 1920x1080 H.264 video that mpv decodes with Vulkan Video (its
frames arrive as 1920x1088). Each file's first lines say what it is made for (the `Made-For` line).

The profiles leave mpv's own deband (`deband`) as you set it: mpv's default is off. If you turned
it on, it runs too, also where Deband runs; set `deband=no` to have Deband alone on those sizes.

Double is the heaviest of them: on a slower graphics card mpv may drop frames, and removing its line
from the `-scaling` profiles helps.

## Player only

| What | Why |
|---|---|
| Motion | It needs the player's own playback; mpv alone cannot run it. |
| Double Max | It runs only on matrix cores: the player turns it on after checking the GPU (Vulkan, on a GPU it knows). |
| Double Stream | Its strength follows the Restore choice the player makes for each video, and the player turns part of Restore off while it runs. |
| Matrix-core forms of Restore and Double | Faster forms the player runs on Vulkan on a GPU it knows; the pack's files give nearly the same picture, on any GPU. |
| Denoise after the Dolby Vision enhancement layer | The player chooses it when it adds the layer to the picture itself. |
| Denoise Temporal | It reads the next frame, which only the player's own mpv build gives. |
| Auto | The player picks per video: whether Restore and Deband run and how strongly, Sharpen by the kind of source, Dither by frame rate and output depth. The sample mpv.conf uses fixed choices. |

Fit to this GPU, Compare and the players' status lines are features of the players, not of the
shaders.

## Tested with

The Chroma files and sample profiles were checked with the player's mpv build and `vo=gpu-next`
on Windows with Vulkan and Direct3D 11. The earlier pack was tested with mpv 0.41 as published.
Other systems and other mpv-based players are untested.

## Licences

- The shaders of Deband, Downscale, Upscale, Denoise and Chroma: the GNU General Public License,
  version 3 only (`LICENSES/GPL-3.0-only.txt`). Restore, Double, Sharpen and Dither: the Apache
  License, Version 2.0 (`LICENSES/Apache-2.0.txt`, `NOTICE`). Each file's first lines name its
  licence. Their source code: `LuxAcris-SOURCE-OFFER.txt`.
- This README and the sample `mpv.conf`: Creative Commons Attribution 4.0
  (`LICENSES/CC-BY-4.0.txt`).
