# Windows installer

How to build, check and sign **LuxAcris-Setup-<version>-x64.exe**, how to build the
[shader pack](#shader-pack) for other mpv players, and how to publish an mpv security update. Making a release (the checklist, the release's files):
[docs/dev/release.md](docs/dev/release.md). Installing, updating and removing Lux Acris: [docs/user-guide/install.md](docs/user-guide/install.md).

Where the rest is owned: the yt-dlp and Deno downloads, [local-player design 11.30](docs/local-player-design.md);
the mpv security updates, [docs/dev/mpv-updates.md](docs/dev/mpv-updates.md); what an upgrade removes,
[docs/dev/names.md](docs/dev/names.md#installer-safety); what an uninstall keeps,
[PRIVACY.md](PRIVACY.md#what-stays-on-your-pc).

## Build

On the Windows development PC:

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[build]'
.\.venv\Scripts\python.exe scripts/build_installer.py --iscc 'C:\path\to\Inno Setup 6\ISCC.exe'
```

Use Inno Setup **6.7.3**, PyInstaller **6.22.3**, and the player's own mpv build in
`.tools\mpv-patched` ([below](#the-players-mpv-build)). The version comes from `pyproject.toml` and must match the extension
manifest. Every bundled input is pinned by SHA-256: every file of the mpv build by
`installer/mpv-patches/SHA256SUMS` (`RUNTIMES` in `scripts/build_installer.py`; the build ships
it as `.tools\mpv`), and the third-party licence texts,
kept in `installer/licenses/` byte for byte as downloaded (or made by a script from pinned sources), in its `SOURCES.json`. The installer ships no yt-dlp, no yt-dlp-ejs and no Deno
(`setup.ps1` installs them in a development checkout for its tests): the build stops when its file list holds one (`shipped_ytdlp`), and the
third-party notices credit yt-dlp as a separate project, not included. A different local
mpv build (another release tag, or any file that differs from `SHA256SUMS`) stops the build;
update `MPV_RELEASE`, `SHA256SUMS`, the notice and mpv's licence texts together. The build needs no network
for the licence texts and stops when one differs from its pin. The player's own licences
(`Licenses/LuxAcris-LICENSE.txt`, GPL-3.0-or-later, and GPL-3.0-only for Deband, Downscale, Motion,
Upscale, Denoise, Chroma and Restore's form after a Dolby Vision enhancement layer;
`LuxAcris-Apache-2.0.txt` with `LuxAcris-NOTICE.txt`, the Apache-2.0 shaders;
`LuxAcris-CC-BY-4.0.txt`, the documentation; `LuxAcris-Logo.txt`, the logo's own terms), dependency
licenses, source links, and the application source are included in the payload. The licence texts
the wheels do not carry (Python's incorporated libraries, Qt's LGPL, the Apache License, the icon
fonts' licences) are the ones of the releases shipped, and a build with another Python, Qt or
QtAwesome stops (`check_licensed_versions`): update the versions and those texts together. What each
component is, its licence and where its text ships: [docs/dev/third-party.md](docs/dev/third-party.md).
The freeze leaves out Qt Virtual Keyboard, Qt PDF, Mesa's software OpenGL and every QtAwesome font
but Material Design Icons 6: `installer/pyinstaller-hooks` replaces PyInstaller 6.22.3's PySide6,
QtGui and qtawesome hooks (a build with another PyInstaller than the pin stops), and the build stops
when one of their files is in the bundle (`left_out`). The players install no font, and the uninstaller removes none
([third-party.md](docs/dev/third-party.md#how-the-build-carries-the-texts)). The build stops too on a Python compiled cache anywhere in the bundle (a
`__pycache__` folder, a `.pyc` or `.pyo` file: `compiled_caches`), which holds the paths of the
machine that compiled it; the frozen core keeps its modules in its own archives.
`Licenses/LuxAcris-SOURCE-OFFER.txt` is the GPL source offer, made from `installer/source-offer.txt`;
its address and distributor are filled in. A field left as `[FILL IN: ...]` in a later edit makes the
build warn and list it in `build-info.json` (`source_offer_unfilled`). A patched mpv's source tarball
and patch go in `MPV_SOURCE` and ship in `Source/`
([third-party: Source offer](docs/dev/third-party.md#source-offer)).
The freezer's DLL search path deliberately excludes unrelated development tools.
The wizard shows the Breakout mark (`WizardImageFile` / `WizardSmallImageFile`), rendered
offscreen by `scripts/app_icon.py` at each scale Inno Setup picks from (100-250 %); the build
needs no network for them.

Build from a clean checkout. `Source/LuxAcris-source.zip` holds every file of the commit the build is
made from, each as committed, with LF line endings. These are the files `git ls-files` lists at HEAD
(`write_source_archive`), each with its SPDX lines; binary files have theirs in REUSE.toml. Nothing
untracked or ignored goes in: no linked folder such as `.venv`, `.tools` or `node_modules`, and no
cache. The zip's comment and `build-info.json` (`source_commit`) name that commit. The
build compiles the working tree, so it stops, before the freeze and again before the zip, when the tree
differs from HEAD: a change, staged or not, or a new file git does not ignore (`source_commit()`). Commit
first, on a branch for a trial build. The extension (`edge-extension/`) and the data the core reads
(`DATA_FOLDERS`: the shaders' mask, the logo, the calibration clips, the mpv scripts, the weights) go into the
bundle as the commit holds them too (`write_commit_folder`, the data staged in `build/data` for the freeze), so a
git-ignored file beside them (a log, a cache) never ships; a key or packed extension among them stops the build.
The extension's folder also gets the licence texts its files name, from the same commit
(`write_extension_licences`; [docs/dev/third-party.md](docs/dev/third-party.md)).

Output: `dist/LuxAcris-Setup-<version>-x64.exe` and its checksum. Everything in
`dist/bundle/LuxAcris` except the frozen core is regenerated on each build.
`--skip-freeze` is only for installer/extension-only changes; it reuses the
frozen core from a previous full build only when the version, `luxacris`,
`scripts/frozen_entry.py` and the Python/package versions are all unchanged.

The frozen core carries the local player's two calibration clips (`luxacris/calibration`,
`sdr-1080p.mkv` and `hdr10-2160p.mkv`, 3.5 MB together), which the preparation screen plays for
Fit to this GPU's first measurements (design 11.22). They are synthetic, made by
`scripts/make_calibration.py` from ffmpeg's `testsrc2` test pattern with added noise:
no third-party footage, nothing to license beyond the player's own. The installed copy's smoke
check (`luxacris/package_check.py`) fails when they are missing; an install without them still runs,
and the Playback log says Fit to this GPU measures the first videos instead.

Launcher icons are drawn at build time (`scripts/app_icon.py`, the Breakout mark from
`luxacris/assets`, hinted drawings at 16/20/24/32 px) into `build/icons`, at 16, 20, 24, 32, 40,
48, 64, 96, 128 and 256 px. Both launchers, `LuxAcris-Browser.exe` and `LuxAcris.exe`, and the frozen
core `luxacris-core.exe` get the same icon, which is also the setup program's icon and the
uninstall entry's. The core is frozen with a version resource too (`--version-file`, written to
`build/luxacris-core-version.txt`): company, description and product `Lux Acris`, file and product
version from `pyproject.toml`. The launchers get theirs from a generated `AssemblyInfo.cs`
(`scripts/build_native_host.py`): description their player's name (`Lux Acris for the browser`,
`Lux Acris`), product and company `Lux Acris`, the same version; `native-host.exe` the same way,
its description `Lux Acris browser connection`, as in its manifests. Before signing, the build reads
these back from the bundle (`check_identity`, `scripts/exe_resources.py`) and stops if a field or
an icon size is missing, also for a core reused with `--skip-freeze`. `python scripts/app_icon.py --extension` redraws the
extension's icons, `--assets` the source runs' `luxacris/assets/breakout.ico`.

To sign, pass an Inno-style command; `$f` is the file and `$q` a quote:

```powershell
.\.venv\Scripts\python.exe scripts/build_installer.py --sign-command 'signtool sign /a /fd sha256 /tr http://timestamp.digicert.com /td sha256 $f'
```

This signs `LuxAcris-Browser.exe`, `LuxAcris.exe`, `luxacris-core.exe`, `native-host.exe`, the
uninstaller and the installer.

The bundle contains a native-host manifest for each browser. Setup offers the Firefox connection on
every installation and selects it by default when Windows lists Firefox. Selecting it registers
`firefox-native-host.json` under the current user’s Mozilla NativeMessagingHosts key. Deselecting it
or uninstalling removes the registration only while it points to this installation. The setup page
and Browser setup use the build’s Firefox release record to name the compatible signed add-on.
[Windows native manifests](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/Native_manifests#registry_location) ·
[Firefox installation](docs/user-guide/install.md#firefox)

### The player's mpv build

The installer ships the player's own mpv: mpv at e470f8986e, the revision of
shinchiro's 20260928 build shipped before, with the patches in `installer/mpv-patches/` (today 56: twenty-one of
mpv's, 31 of libplacebo's, four of FFmpeg's; each described in docs/dev/third-party.md. mpv's: the option `--sub-ass-color-space=<video|srgb>`, which lets styled
subtitles over SDR video on an HDR output be drawn in sRGB, as over HDR video, local-player design 11.13;
`vo-passes` listing up to 128 passes a frame (`0002-*.patch`); the property `glsl-shaders-disabled`, the user
shaders libplacebo disabled after they failed, which the player reads instead of guessing from the log
(`0003-*.patch`); a Dolby Vision profile 7 video's enhancement layer, split off its video track, at the base
layer's file positions, so that a subtitle or audio track picked during play gets its packets (`0007-*.patch`:
upstream, mpv's demuxer refuses the seek that fetches them, local-player design 11.18); image subtitles (Blu-ray, DVD) enlarged with the libplacebo scaler the option `--image-subs-scale` names, with `--image-subs-scale-antiring`, which the player sets to Lanczos with full anti-ringing (`0010-*.patch`, local-player design 11.12: upstream samples them once, bilinear, as it draws them, which softens their edges). libplacebo's: the HDR
frame average weighted by picture area (`libplacebo-0001-*.patch`: mpv's tone mapping differs from upstream mpv's on HDR pictures with black areas, docs/plugins/downscale.md); no black
point compensation from a PQ video to a PQ output whose black is at or below the video's
(`libplacebo-0002-*.patch`: on such an output a scene below the target's peak is left as it is by every tone
curve, local-player design 8); a user shader's transfer helpers only where its text calls them
(`libplacebo-0003-*.patch`: its pass no longer changes with the output, so on Direct3D 11 a new output
recompiles none of them); Direct3D 11 timer readings that end before they start skipped (`libplacebo-0004-*`);
the Dolby Vision enhancement layer's codes taken as full range, as its NLQ metadata is (`libplacebo-0005-*`);
a PQ video's MaxCLL below its mastering peak (and not below MaxFALL) as the tone curve's peak when only static metadata is known
(`libplacebo-0006-*`, local-player design 8); and, as an option (`compact_hook_fbos`; where the player sets it:
[design 11.9](docs/local-player-design.md#119-vulkan-by-default)), hook outputs at the components their shaders declare (`libplacebo-0007-*`); as an option (`output_fbos_float32`), the output stages in 32-bit float (`libplacebo-0008-*`); the frame's signature for user shaders (`libplacebo-0009-*`), with mpv's frame parameters for them (`0004-*.patch`); as an option (`peak_gpu_smoothing`, which the player sets: local-player design 8), HDR peak detection's results kept on the GPU, also where mpv's scaler enlarges the video (`libplacebo-0010-*`); Direct3D 11 buffers that can be polled (`libplacebo-0011-*`); `//!PERSIST`, a user shader pass's own output for the frame before (`libplacebo-0012-*`); the next frame's planes for user shaders, `NEXT_<plane>` (`libplacebo-0013-*`), with mpv mapping that frame for them (`0005-*.patch`); as an option (`overlays_sdr_blend`, which the player sets unless `LUXACRIS_SUBTITLES_AS_ON_SDR=0`: local-player design 8), subtitles on a PQ output blended as on an SDR one (`libplacebo-0014-*`; on Vulkan with its swapchain's images made copyable, `libplacebo-0020-*`), with screenshots mpv can blend them on alike (`0006-*.patch`); and the second and third frames after the image for user shaders, `NEXT2_<plane>` and `NEXT3_<plane>` (`libplacebo-0015-*`), the next three frames at the output stage, `NEXT_OUTPUT` to `NEXT3_OUTPUT`, each rendered with the picture's crop at the output's size without subtitles, again for every screenshot and every picture drawn without the frame mixer, and in the mixer once for a picture shown on several refreshes until the picture or its subtitles change (`libplacebo-0016-*`), rendered through the user shaders at the stages before (`libplacebo-0021-*`, a `//!PERSIST` pass keeping its output for each of them, `libplacebo-0022-*`), with mpv mapping as many frames at a time for them, and the frames those stages read after each (`0011-*.patch`), from the first frame after a start or a seek on (`0008-*.patch`; a fixed pool of hardware frames, as Direct3D 11's, is made when decoding starts, and mpv's log warns when such a shader, loaded later, needs more than it holds); and a hook stage after the colour conversion and before the frame mixer, `CONVERTED`, whose result the mixer keeps with the frame, so its passes run once per video frame rather than at every refresh (`libplacebo-0017-*`; the player hooks Sharpen there on a full-range output where Motion runs no form for frames faster than the refreshes: [plugins/sharpen.md](docs/plugins/sharpen.md)); and plane hook stages before the film grain a stream asks for, `LUMA_PREGRAIN`, `CHROMA_PREGRAIN` and `RGB_PREGRAIN`, with AV1's chroma grain scaled by the decoded luma even where a luma hook enlarges it (`libplacebo-0018-*`; the player hooks Denoise, Restore and Deband there, [design 11.12](docs/local-player-design.md#1112-pipeline-order-measured)); and a hook stage after a Dolby Vision full enhancement layer is added, `DOVI_COMPOSED`: the picture with the layer, as BT.2020 Y'CbCr in limited range at the base layer's depth, in 32-bit float, at the whole frame's size (a crop applies after it), for every frame with the layer (`libplacebo-0019-*`; the player hooks Restore and Deband there on Vulkan: [design 11.18](docs/local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise))). FFmpeg's: on a flush (a seek, and a file's start: mpv decodes an H.264 file's first packet and flushes), H.264's Direct3D 11 hardware decoders make a new video decoder and its Vulkan one resets its video session, so the hardware keeps nothing of the pictures before the seek (`ffmpeg-0001-*`: upstream, the AMD RX 9070 XT repeated pictures for up to 16 frames after seeks to a keyframe that is not an IDR picture in films whose encoders reorder 4 frames). A flush with no picture decoded since the last one makes nothing new. When Direct3D 11 cannot make the new decoder, or Vulkan cannot reset its session, the pictures after the flush fail (an error in mpv's log), mpv decodes with its next method, and the player's Playback log says so. And a Blu-ray subtitle track's palettes converted with the colour matrix of the video (`ffmpeg-0002-*`, set as `palette_colorspace`, which mpv gives it: the video's, from its container until the first picture is decoded where the container has one, as Matroska, then the decoded picture's, `0009-*.patch`): a UHD Blu-ray codes them with its HDR video's, BT.2020's, and upstream converts every palette above 576 lines with BT.709's, so coloured subtitles came out with their hues off. A file that pairs BT.2020 video with subtitles taken from a 1080p BT.709 disc now shows their colours slightly off the other way; white and grey are the same either way, and nothing in the stream tells the two apart. A subtitle or OSD texture is uploaded only when it changes (`0012-*.patch`); `vo-passes` read within 5 s of the read before comes from the last frame's copy, without waiting for the VO thread; a first read or one after a longer gap waits as upstream (`0013-*.patch`); libplacebo's log level follows mpv's at each frame the video output draws (`0014-*.patch`: upstream sets it when the output starts, so a level a client asks for later never reached libplacebo's messages); the next frame rendered ahead, as an option: where `--next-frame-ahead` is set and the frames are synced to the display, each new frame's once-per-frame stages render on a second renderer through a GPU that records their work (`libplacebo-0023-*`) and is issued in shares over the refreshes before the frame is shown, the frame taking that render where its parameters, target and output are the ones it was made for, otherwise rendering where it arrives (`libplacebo-0024-*`, with mpv mapping one frame more at a time for it and issuing the work before its queue frees frames, `0015-*.patch`); Dolby Vision's offsets (L3) and trims (L2) read from the stream and, as the options `--hdr-offsets` and `--hdr-trims` (off by default), applied on libplacebo's tone curve by our own rule, not Dolby's display management: the offsets added to the dynamic peak and average, the trims for the output's peak (100 nits for an SDR output) interpolated in PQ between the nearest targets and applied after the curve as slope, offset and power (the ASC CDL form) with a saturation gain (`libplacebo-0025-*`, `0016-*.patch`; not on frames whose peak is detected); Dolby Vision's scene black (L1's minimum), its source display's primaries (L9), its static light levels (L6) and its trims for a target an L10 block gives (L8), read from the stream and, as the options `--hdr-scene-black`, `--hdr-source-gamut` and `--hdr-static-levels` (off by default; L8 with `--hdr-trims`), used as the tone curve's source black, the gamut mapping's source gamut and MaxCLL and MaxFALL where L1 is not read (`libplacebo-0026-*`, `0017-*.patch`); the tone-mapping pass names the trim in use and the title's trims it comes from (`libplacebo-0027-*`); Room's correction for a viewing room brighter than the one the video was graded for (BT.2390's surround correction) inside the colour mapping of the image to a PQ output, after tone and gamut mapping, also where the image needs no other mapping, not on subtitles or the OSD, as the libplacebo options `surround_power` and `surround_peak` (off by default) (`libplacebo-0028-*`); Brightness, Contrast and Saturation inside the conversion of the image to the output, on an SDR output's signal at the conversion's end, on a PQ output in the colour mapping's linear light before the surround correction, also where the image needs no other mapping, not on subtitles or the OSD, as the libplacebo options `levels` and `levels_*` (off by default) (`libplacebo-0029-*`); a screenshot that needs no peak detection, such as an HDR PNG at the video's own signal, leaving the window's detected HDR peak as it is (`libplacebo-0030-*`); libplacebo's dither reading its matrix at a window coordinate the draw passes over the rectangle it draws, where upstream reads `gl_FragCoord`: the same pixels at a lower cost (`libplacebo-0031-*`); as the option `--hdr-scene-ahead` (off by default), each scene of an HDR10 video measured seconds ahead of playback on a second Direct3D 11 decode, its peak and average given to the tone curve with the scene's frames from its cut on, with the property `hdr-scene-ahead-state` saying whether it runs and why not (`0018-*.patch`); a video output for encode mode, `gpu-next-lavc`, that writes the picture `gpu-next` renders, with the player's shaders, to a file through an encoder, without a window (`0019-*.patch`; the player's Processed copy runs on it: [design 11.38](docs/local-player-design.md#1138-processed-copy)); the command `set-options`, which sets the renderer's options of a map together, all or none of them, and the renderer taking new values at the update the core sends after a command instead of at each draw (`0020-*.patch`; the player sends each picture change so: [design 3](docs/local-player-design.md#3-mpv-mapping)); the screenshot commands' third argument, `options`: a map of the renderer's options (as `set-options` takes) that one screenshot renders with, never the window's, which keeps its own (the screenshot runs the window's shaders for the frame shown and names no other); one it cannot take (not the renderer's, not one the screenshot's render has, or a shader the window does not run) refuses the screenshot, named in the log (`0023-*.patch`; the player's shots rendered to another output than the window's say so: [design 11.29](docs/local-player-design.md#1129-screenshots-as-shown-text-subtitle-style-file-types-per-video-picture-choices)); and Direct3D 11's decoder submits each frame's decode at its end (`ffmpeg-0003-*`), so the picture is decoded when the renderer maps it; and AMD's encoders, refused a picture outside the sizes the encoder takes on the GPU, name those sizes (`ffmpeg-0004-*`; the copy ends with them as its reason). libplacebo (c42968d8) and FFmpeg
(939c2c733, configured `--enable-gpl --enable-version3`) are built from their own repositories at the
revisions of that shinchiro build, libbluray from its own at the release 1.5.1 (a24f4fad, the version
shinchiro's build reports; with libudfread, its submodule, compiled in), and libdvdread 7.1.1 (MSYS2's
version) from its release archive without libdvdcss (`-Dlibdvdcss=disabled`). Every other library is a package
of MSYS2's UCRT64 environment. MSYS2's libdvdread links `libdvdcss-2.dll`, a CSS-decryption library, so the
build would ship it; this one loads `libdvdcss-2.dll` when it opens a DVD, only where the viewer has one
(Windows' DLL search: beside `mpv.exe`, System32, PATH), and the build ships none: unencrypted DVDs and Blu-ray
folders play, and a CSS-encrypted DVD needs the viewer's own libdvdcss. MSYS2's libbluray is 1.5.0, which crashed mpv (an access violation in
`libbluray-4.dll`) on opening a Blu-ray folder or image whose clip has no EP map, as the tests' synthetic
discs have: 1.5.1 checks for the empty table. The
result is `mpv.exe` with its DLLs beside it in `.tools\mpv-patched` (not a single static `mpv.exe` as
shinchiro's); `build_installer.py` ships it as `.tools\mpv`. The Vulkan loader (`vulkan-1.dll`, MSYS2's) is not
beside `mpv.exe`, where Windows would load it before its own, but in `vulkan-loader\` below it: mpv uses
Windows' own loader (System32) wherever there is one, and the player puts that folder on mpv's PATH only where
System32 has none and says so on the Renderer line; a System32 loader too old for the build stops the player with
that reason (`luxacris/vulkan_loader.py`, docs/local-player-design.md 11.9).
mpv.exe imports the loader, so without any it would not start at all. This build is the only mpv a player
started from a checkout runs (`python -m luxacris`, `.venv\Scripts\luxacris.exe`, a shortcut to either), with
`LUXACRIS_MPV` unset: `.tools\mpv-patched\mpv.exe`, when its files are whole: every file its `SHA256SUMS` lists
with that SHA-256 and no other, and its `luxacris-install.json` for that `SHA256SUMS` (`luxacris/config.py`
`checkout_mpv`: a whole build checked once per process, on a worker thread from the launch; a missing or
broken one looked at again at the next mpv start, so one built meanwhile is found). Without it, or with a broken one,
no mpv starts: the player says why and to build it (or set `LUXACRIS_MPV`), as for a `LUXACRIS_MPV` that names no
file. The Playback log names the build at mpv's start ("Player: mpv build 20261227 (this checkout's own build)"),
and so do the I overlay's mpv line and the diagnostics. `LUXACRIS_MPV` overrides it; an installed player runs its
own `.tools\mpv` (or its security update). The tests run it too (`tests/conftest.py` pins `LUXACRIS_MPV` to it
where the caller sets none; docs/dev/testing.md). A fresh checkout gets this build with `scripts/bootstrap.py` (`setup.ps1`
runs it): `LuxAcris-mpv-<build>.zip` from its version's release (`scripts/build_release.py` uploads it), taken only when its
files are the ones `installer/mpv-patches/SHA256SUMS` lists and it carries every patch mark; a version not released
yet stops with how to build it. shinchiro's build, whose revisions this build takes, is not fetched; a `.tools\mpv`
from before is kept and nothing runs it. The player asks its mpv for the option at each start, and
one without it keeps the video's greys there and says so in the Playback log.

FFmpeg finds no SPIR-V compiler: `build-mpv.sh` puts stand-ins for `glslc`, `glslang` and
`glslangValidator` that fail first on its configure's `PATH`. So it has none of the Vulkan parts that
compile shaders: the compute-shader decoders (FFV1, ProRes, ProRes RAW, DPX, APV), the 19 `*_vulkan`
filters (among them `bwdif_vulkan`, which mpv would insert by itself for interlaced Vulkan Video frames,
in place of the player's `vulkan-copy` deinterlacing on the CPU) and the FFV1, ProRes and APV Vulkan
encoders, as in shinchiro's build. Built with them, Vulkan decoding of an FFV1 clip reset the display
driver twice on the RX 9070 XT. The Vulkan Video decoders (AV1, H.264, HEVC, VP9) and
encoders (AV1, H.264, HEVC) stay, and mpv and libplacebo keep their own shader compiler (shaderc,
linked). The build stops when FFmpeg's `config_components.h` holds any other Vulkan part.

**What the build has** (each help list of `mpv --no-config`): 69 protocols (`dvd://`, `dvdnav://`, `bd://`, `srt://`,
`sftp://` among them; it reads a CSS-encrypted DVD only with the viewer's own libdvdcss), 155 hardware decoders (D3D11VA, DXVA2,
Vulkan, NVDEC, CUDA, QSV, VAAPI, each with its copy mode), 302 video and 136 audio filters, 4 audio
outputs, 223 audio decoders, 128 video and 82 audio encoders (NVENC, QSV and AMF among them). Every
`LUXACRIS_HWDEC` value the player offers on Windows (`gpu_api.HWDECS`) is in the build;
`tests/test_installer_build.py` asks the build. Not in it:

| Missing | Why |
|---|---|
| `--vo=sixel` | MSYS2 has no libsixel package |
| the `subrandr` demuxer and subtitle demuxer | MSYS2 has no subrandr package |
| `--gpu-context=angle` | MSYS2's angleproject is 2.1 (2017), older than mpv's ANGLE code needs; shinchiro's build lists it but ships no `libEGL.dll`, so it does not start there either |
| the `libdavs2` and `libuavs3d` decoders (AVS2, AVS3 video) | MSYS2 has no davs2 or uavs3d package |
| AviSynth+ scripts as input (FFmpeg's `avisynth` demuxer) | MSYS2 packages no AviSynth+ headers |
| the PDF manual, `libmpv-2.dll` | the player runs `mpv.exe` and ships no manual |

Nothing is added (`--vo=caca` and the like are off). The version reads clean,
`mpv v0.41.0-1108-gd5ba1d0eb`: `build-mpv.sh` commits each patch in its tree (`NNNN-*.patch` in mpv's,
`libplacebo-NNNN-*.patch` in libplacebo's, `ffmpeg-NNNN-*.patch` in FFmpeg's) with a fixed author and date, so the same sources give the same
version (libplacebo's `v7.360.0-163-g…` beside v7.372.0), and the build stops on `-dirty`.

Once, the toolchain (nothing is installed in Windows: MSYS2 is a folder, no installer runs):
1. Download `https://repo.msys2.org/distrib/x86_64/msys2-base-x86_64-20260927.tar.xz`
   (SHA-256 `ea2f31a0b6ade63914ce441ffb022f0f6aa96982bfefa2326460a26d5fb01322`, the digest GitHub lists for
   the same file in msys2-installer's release 2026-09-27) into `.tools\msys2-download\` and extract it with
   `tar -xf` into `.tools\` (`.tools\msys64`).
2. In `.tools\msys64\usr\bin\bash.exe -lc` with `MSYSTEM=UCRT64` and `CHERE_INVOKING=1` (no window of its
   own; not `msys2_shell.cmd`, which opens one): `pacman -Syuu --noconfirm` twice (the first updates
   MSYS2's core and ends the shell), then `bash installer/mpv-patches/setup-msys2.sh` (the packages; it
   removes MSYS2's own FFmpeg, libplacebo and libbluray, which the linker would take in place of the
   build's). One `.tools\msys64` serves every checkout. `build-mpv.sh` stops while MSYS2's `libbluray.pc` is
   installed: run `setup-msys2.sh` again, or `pacman -Rdd --noconfirm mingw-w64-ucrt-x86_64-libbluray`.

Each build, the same shell, under `scripts/io_guard.py` (below-normal priority; it pauses while a video player is in front):

```powershell
.\.venv\Scripts\python.exe scripts\io_guard.py mpv-build -- powershell -NoProfile -Command "`$env:MSYSTEM='UCRT64'; `$env:CHERE_INVOKING='1'; `$env:RELEASE='20261227'; .tools\msys64\usr\bin\bash.exe -lc 'bash installer/mpv-patches/build-mpv.sh'"
```

`build-mpv.sh` uses the `.tools` of the clone's first checkout (every worktree of a clone shares it), or the
tree's own in a folder without git (the Source zip); `OUT` names another result folder (for a trial beside the
pinned one). It fetches the four sources at their exact commits into
`.tools\mpv-build\src` (treeless
clones, so `git describe` finds mpv's tags; a clone that already has the commit is not fetched again),
libdvdread's release archive into `.tools\mpv-build\sources` (once, checked against its SHA-256; VideoLAN's
GitLab, the file MSYS2's source package holds), and
`collect-sources.py` downloads only what `.tools\mpv-build\sources` lacks, so a rebuild of the same sources
needs no network), commits the patches there (mpv's, libplacebo's and FFmpeg's), builds into
`.tools\mpv-build\prefix`, and writes `.tools\mpv-patched`: `mpv.exe`, `mpv.com`, FFmpeg's program
`ffmpeg.exe` (the only one of FFmpeg's programs built; it runs on the build's own DLLs, and a processed copy
puts its picture and tracks together with it), the DLLs the two load
that are not Windows' own (found with `ntldd`, this build's in place of MSYS2's of the same name, as Windows
loads the one beside `mpv.exe`, and none that nothing in the folder loads: the build drops only libdvdcss
there and stops on any other; the Vulkan loader in
`vulkan-loader\`; no `d3dcompiler_43.dll`, which shinchiro's build carries: mpv
and libplacebo load Windows' `d3dcompiler_47.dll` first, docs/dev/third-party.md, Not shipped),
`msys2-packages.txt` (each DLL: this build's, or its MSYS2 package, version and the package file's
SHA-256; and as `static` each package whose code is in the build without a DLL of its own: the static
archives on the link lines, the MinGW-w64 runtime, the NVIDIA, AMD, Vulkan, SPIR-V and VapourSynth
headers the build compiles from), `licenses\<name>\`, `corresponding-source.txt`, `SHA256SUMS` (every file below the folder) and
`luxacris-install.json` (release, the release of its binaries, digest, the four commits, libdvdread's version
and the patches' SHA-256). It never runs mpv, and it stops when a libplacebo, FFmpeg, libbluray or libdvdread DLL
is not the build's own, when `libdvdcss-2.dll` is in the result or its libdvdread imports it, when there is no
Vulkan loader,
when its configuration (mpv's `config.h`, FFmpeg's `config.h` and `config_components.h`) lacks the disc
libraries (`dvd://`, `dvdnav://`, `bd://`, `bluray://`), `srt://`, `sftp://` or `https://`, or a hardware
decoder of D3D11VA, DXVA2, Vulkan, NVDEC, VAAPI and QSV, when FFmpeg's has a Vulkan filter, when mpv's tree
is `-dirty` (`git describe`, as mpv's own build asks it) or is not the one mpv's version names, or when
`mpv.exe` lacks the patch's `--sub-ass-color-space`, or libplacebo's DLL lacks its patch or was built from
another tree than its own (`git describe`), or FFmpeg's libavcodec lacks its patch or FFmpeg's version names another
tree than its own. `tests/test_installer_build.py` asks the built mpv
the same (console queries, no window), the pinned build in `.tools\mpv-patched` or a new one before it is
pinned: `LUXACRIS_MPV` naming its `mpv.exe`.

No folder of the build machine is in what ships. The compiler writes the build folder as `/mpv-build` and
MSYS2's as `/msys64` (`-ffile-prefix-map` in `CFLAGS` and `CXXFLAGS`, for the path the folder is reached
through and its real one: `__FILE__` of the headers compiled in, such as libplacebo's in FFmpeg's
`libavfilter`); FFmpeg's configure line, which its libraries report (`mpv -v`), names the prefix
`/mpv-build/prefix` (`config.h` rewritten after configure), and mpv's names none (its `meson setup` has no
`--prefix`: mpv is not installed). The build stops when a file of the result holds the build folder, the
checkout, `.tools`, MSYS2's folder or the user's profile folder (`cygpath -F 40`, else `USERPROFILE`; the build
stops without one) in any letter case, with either slash or doubled backslashes, in UTF-8 or UTF-16 LE
(`installer/mpv-patches/machine-folders.py`; `.tools\mpv-build\machine-folders.txt` lists the folders). MSYS2's own DLLs carry the source paths of MSYS2's package builds, as published.

The licences and the source: `installer/mpv-patches/collect-sources.py` (run by the build) downloads the
MSYS2 source package of each package in `msys2-packages.txt` (`https://repo.msys2.org/mingw/sources/`, each
once), GitHub's archives of mpv, libplacebo (with its submodules) and FFmpeg, and VideoLAN's GitLab's of
libbluray and its libudfread (`https://code.videolan.org/videolan/<name>/-/archive/<commit>/...`) into
`.tools\mpv-build\sources`, records libdvdread's release archive there (`--release`), and writes
`licenses\<name>\`: each package's texts from MSYS2's
`share/licenses/<name>`, or, for the packages that install none there (fftw, lame, libass, libbs2b, libidn2,
libssh, libvorbis, libvpx, libx264, luajit, lz4, openal, x265, zimg), the licence files at the top of its
source; FFmpeg's, libplacebo's (with those of fast_float, glad and the Vulkan headers, compiled into it),
libbluray's (with libudfread's), libdvdread's and mpv's from their trees. It stops when a package has no licence text. `corresponding-source.txt` lists every
downloaded file with its SHA-256 and URL.

On a current desktop CPU a build takes about 11 to 15 minutes, FFmpeg 6 to 8 of them; disk: 3.6 GB for
`msys64`, 2.2 GB for `mpv-build` (its sources, the four trees and their build folders), 158 MB for the
result (241 files, 97 DLLs: 96 beside `mpv.exe`, the Vulkan loader in `vulkan-loader\`). Then copy its `SHA256SUMS`, `msys2-packages.txt` and `corresponding-source.txt` to
`installer/mpv-patches/` and set `MPV_RELEASE` in `scripts/build_installer.py` to its release: the
installer build checks every file against them. Then archive the build with its source in the runtime
archive (`LUXACRIS_RUNTIME_ARCHIVE`, by default `%LOCALAPPDATA%\LuxAcris\runtime-archive`; keep it on a
drive that is backed up: its builds cannot be downloaded again):

```powershell
.\.venv\Scripts\python.exe scripts\io_guard.py archive-mpv-patched -- .\.venv\Scripts\python.exe scripts\archive_runtime.py mpv-patched
```

It copies `.tools\mpv-patched` to `installed\`, each file `corresponding-source.txt` names to `source\`
(checked against it), `installer\mpv-patches` to `source\installer\mpv-patches\` and the check `build-mpv.sh` runs
(`luxacris\mpv_build.py`, with the package's `__init__.py`) to `source\luxacris\` (the repository's
layout: `build-mpv.sh` there builds from `source\`), in
the archive's `mpv-patched\<release>\` with a `manifest.json`. It never overwrites: a
second build with the same release and other files stops, so a changed build takes a new release.
The installer build takes mpv's
archive for `Source\` (`MPV_SOURCE`) from there.

A change to the packaging, the licence texts or the source record alone needs no new compile:
`REPACKAGE=<release>` (with a new `RELEASE`) runs only the steps from packaging on, with the binaries the
last full build left in `.tools\mpv-build`, and only if they are that release's, as archived. The
source trees must be at the pinned commits, with mpv, libplacebo and FFmpeg carrying exactly this folder's patches as that
build's `luxacris-install.json` records them. After `strip`, every binary must equal the archived one but for
its PE time stamp and checksum (`FILE_HEADER.TimeDateStamp`, `OPTIONAL_HEADER.CheckSum`, which `strip`
writes anew: `installer/mpv-patches/same-binaries.py`). Anything else stops the build.
`luxacris-install.json` names the release whose binaries it carries (`binaries`). A build tree without mpv's upstream commit under `refs/luxacris/upstream`:
`REPACKAGE` and `collect-sources.py` stop and ask for a full build first.

The build is reproducible in its sources (four commits and the patches) and its configuration, not byte
for byte: pacman installs MSYS2's packages at their current versions, so a later setup can take newer
libraries (the versions used are in `msys2-packages.txt`, and their source packages in the runtime
archive), and the PE headers carry link times. Each patch leaves a mark in `mpv.exe`, the libplacebo DLL or FFmpeg's libavcodec DLL;
what checks the marks, and where a new patch adds its own: [docs/dev/mpv-updates.md](docs/dev/mpv-updates.md).

## Shader pack

The release's shaders for other mpv players, `LuxAcris-Shader-Pack-<version>.zip`: every plugin
shader that runs in a plain mpv, a sample `mpv.conf`, the README (the user page
[docs/user-guide/shader-pack.md](docs/user-guide/shader-pack.md), CC-BY-4.0), the licence texts
(`LICENSES/GPL-3.0-only.txt`, `LICENSES/Apache-2.0.txt`, `LICENSES/CC-BY-4.0.txt`, `NOTICE`) and
`LuxAcris-SOURCE-OFFER.txt`, made from `installer/shader-pack-source-offer.txt`:

```powershell
.\.venv\Scripts\python.exe scripts/build_shader_pack.py
```

* Output: `dist/shader-pack/LuxAcris-Shader-Pack-<version>/`, its `.zip` and the zip's `.sha256`.
  The version comes from `pyproject.toml` (`--version` sets another). The zip's entries carry a fixed
  time, so the same tree gives the same zip.
* The shaders are the player's own text, made through `luxacris/plugin_shaders.py` as the test pack
  and the golden frames make them (Deband's bundles as `python -m luxacris.pmp_deband --release`
  writes them), named plainly (`luxacris-<plugin>-…glsl`, no digest). Their headers gain a title
  (Sharpen, Dither) and the source line (Restore, Double, Sharpen, Dither) where the generator
  writes none; the passes are unchanged.
* What is in it and what stays in the player, with the reasons: `PLUGINS`, `PLAYER_ONLY` and
  `PLAYER_ONLY_FORMS` in the script; the formats the sample `mpv.conf` covers: `FORMATS` (one auto
  profile per format, chroma siting and GPU API).
* The source offer points to the source archive published in the same release: publish both together.
* Checks: `tests/test_shader_pack.py` (routine: files, headers, licences, the README against the
  plugins and the player-only list, the profiles); in the tests' mpv (the player's build; `LUXACRIS_MPV`
  for another), on Vulkan and Direct3D 11, `tests/test_shader_pack_mpv.py` with
  `LUXACRIS_INTEGRATION=1`: one file per plugin in the tier, every file with
  `LUXACRIS_RELEASE_TESTS=1`, and the sample `mpv.conf` on three videos.

## Validate a build

```powershell
.\.venv\Scripts\python.exe scripts/test_tiers.py --integration --hidden-desktop --release
node --test tests/extension.test.cjs
```

`--release` runs the real-GPU and hidden-desktop tests with the mpv that ships: `LUXACRIS_MPV` set to the main
checkout's `.tools\mpv-patched\mpv.exe` (it stops when that is missing), unless `LUXACRIS_MPV` names another.

`tests/test_app_identity.py` checks the built bundle's executables (icon sizes, the core's
version resource) whenever `dist/bundle/LuxAcris` was frozen from the checkout's sources; `python scripts/exe_resources.py <exe>` prints
them for any file.

The packaged core also accepts an explicit development check:

```powershell
& 'C:\path\to\installed Lux Acris\luxacris-core.exe' --package-check 'C:\temp\luxacris-report.json'
```

This checks the bundled mpv version, guide tabs/copy buttons, real GPU playback,
pause, speed, seeking, the picture chain (mpv holds exactly the stages the player says run, in
their order, Downscale and Sharpen among them unless the player says why not; listed as the
report's `effects`, the reasons as `effects_off`), comparison and
shutdown, and opens
a clip in the local player (yt-dlp on for Open URL, its hook given Automatic's copy by path, or a path that does not exist when there is none, never run for the local file), and that the install folder holds no yt-dlp or Deno and the frozen core no `yt_dlp` or `yt_dlp_ejs` module, using isolated player settings, with the local player's jump list and media flyout off. The report's `ytdlp_key` is the pinned yt-dlp key's fingerprint, checked against its own self-signature in the frozen build. It renders guide previews next to the report. It does
not install or manipulate a browser extension. Run it with a clean PATH to detect
accidental dependencies on the build PC. Its player settings are isolated, but it reads and may
write the real Fit to this GPU cache (`%LOCALAPPDATA%\LuxAcris\gpu-fit.json`), the Playback log and the
shared shader cache (`%TEMP%\LuxAcris`) unless `LOCALAPPDATA` and `TEMP` are moved. The guide's copy
buttons write the clipboard while it runs. Its copies are kept out of Windows' clipboard history and cloud
sync (`ExcludeClipboardContentFromMonitorProcessing`, `CanIncludeInClipboardHistory`,
`CanUploadToCloudClipboard`), and its earlier content is put back afterwards, the same way, but only while
the clipboard still holds the check's own last text (a copy made meanwhile stays). Formats Qt cannot read
are not put back: handle-based ones such as an enhanced metafile, a bitmap-only image or owner-display
content; delayed-rendered formats are rendered when they are read.

Its windows stay off the desktop (`luxacris/offscreen.py`):
- The guide and both players are placed off-screen (-10000, -10000) before they are shown, shown without
  activation and never take focus. Any other Qt window it shows, a widget's or a bare `QWindow`, is put
  back off-screen and shown without activation the same way, before Windows shows it. A popup activates
  itself even off-screen: the check fails if one is shown. A modal window (a dialog waiting for an answer
  nobody could give) is closed at once and fails the check. File dialogs are Qt's own in the check
  (`AA_DontUseNativeDialogs`), so one is closed like any modal window.
- A window made outside Qt (through Win32, by the check or a program it started, such as mpv) sends Qt no
  event. Every 0.2 s while the check's interface runs, and once more at the end, the check looks for any
  visible top-level window of those processes that lies on a screen (`offscreen.SWEEP_MS`); one it finds is
  moved off-screen without activation and fails the check. It has been on the desktop by then, so the check
  reports it rather than prevents it. Windows' input indicator, which a window of the check shows while it
  has the keyboard, counts too. A process counts as started by the check only if it started after the
  process it names as its parent (Windows gives an ended process's id to a new one), and only while Windows
  still knows that parent.
- Windows' own error boxes (a missing DLL, a crash's "stopped working") are turned off for the check and
  the processes it starts (`SetErrorMode`): they fail with an exit status instead.
- Their mpv renders there (`--force-render=yes`) and is muted (`--mute=yes`).
- A watchdog ends the whole check after 150 s (`package_check.WATCHDOG_S`): it ends the check's mpv,
  removes its temporary folder (the test clip) and writes the report, saying `timed out`
  (check_installer gives it 180 s). It is a Python thread: a check stuck in a native call that holds the
  interpreter keeps it from running. check_installer's own time limit ends such a check; run by hand as
  below, it waits until it is ended (Task Manager).
- The report's `windows` lists the windows shown, `windows_moved_back` how often one had to be put back
  (0 expected), `popups`, `dialogs` and `stray_windows` (class, title, `this` process or one it
  `started`) what failed it; they are written whether it passes or fails.

Off-screen rather than on a hidden desktop: the check stays the one packaged process that writes the
report `check_installer.py` reads, and its windows and mpv run as in the routine and real-GPU tests,
every pass rendered on the GPU through the player's own window. A hidden desktop would add a second
process and a desktop runner to the package (the tests' `tests/hidden_desktop.py`) for what only it
gives, real activation, popups and mouse capture, and the check uses none of them. Since its windows are
never activated, it does not run what activation starts: the player's display and HDR re-check when its
window becomes active (`PlayerWindow.changeEvent`, `display.maybe_reprobe`). It shows no HDR output either
(an off-screen window gets no HDR10 surface on AMD Vulkan); HDR output in a real, activated window is
`tests/test_hdr_hidden_desktop.py`'s.

`scripts/locked_run.py` does not count off-screen windows as a player, so the check runs under it (class
gate) inside `scripts/fgwatch.py`, which must report 0 foreground changes. locked_run pauses a job while a
video player is in front: the check's own time limits (up to 20 s a step) run on, so a pause during the check
fails it by timeout; run it again. locked_run takes its lock in `%LOCALAPPDATA%\LuxAcris\locks` unless
`LUXACRIS_LOCK_DIR` names a folder: set that before moving `LOCALAPPDATA`, as below, or the check holds a
lock of its own and runs beside other GPU jobs. The same `main()` runs from the checkout in
`tests/test_package_check_mpv.py` (`LUXACRIS_INTEGRATION=1`, its bundle-only part left out, the
foreground sampled while it runs), and the keeper's real show on a hidden desktop in
`tests/test_offscreen_hidden_desktop.py`. Isolated, on a built bundle, from the checkout:

```powershell
$s = 'C:\temp\luxacris-check'    # an empty scratch folder
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
New-Item -ItemType Directory -Force "$s\localappdata", "$s\temp", "$s\logs" | Out-Null
if (-not $env:LUXACRIS_LOCK_DIR) { $env:LUXACRIS_LOCK_DIR = "$env:LOCALAPPDATA\LuxAcris\locks" }
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:LOCALAPPDATA = "$s\localappdata"; $env:TEMP = "$s\temp"; $env:TMP = "$s\temp"
$env:LUXACRIS_GPU_FIT_CACHE = "$s\gpu-fit.json"; $env:LUXACRIS_LOG_DIR = "$s\logs"
$env:LUXACRIS_OVERLAY_LOG = "$s\overlay.log"; $env:LUXACRIS_HDR_MARKER = "$s\hdr-restore.json"
$env:LUXACRIS_DISPLAY_MARKER = "$s\display-mode.json"
& $py scripts/fgwatch.py -- $py scripts/locked_run.py --class gate package-check -- `
    "$PWD\dist\bundle\LuxAcris\luxacris-core.exe" --package-check "$s\report.json"
```

Live browser verification is a separate
step after manually loading/reloading the extension.

Installer lifecycle check (development machine; preserves existing browser
registrations and uses a separate folder with spaces and Unicode). It runs the package check twice
(the core's and the browser launcher's), so it takes the GPU lock, inside the foreground watcher:

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py scripts/fgwatch.py -- $py scripts/locked_run.py --class gate installer-check -- `
    $py scripts/check_installer.py dist/LuxAcris-Setup-<version>-x64.exe
```

It turns Windows' own error boxes off for itself and every process it starts (`SetErrorMode`), and runs
the launchers' check modes (`--package-check`, `--self-check`) unattended: a core that fails gives its error
on the launcher's stderr and in its exit status, never the error box a user's start shows
(`scripts/app_launcher.cs`, `Unattended`); check_installer reports that error with the check's own report.
Every player, launcher and native host it starts keeps its per-user state in `.cache/installer-qa`: the
display and HDR markers (`LUXACRIS_DISPLAY_MARKER`, `LUXACRIS_HDR_MARKER`), so a check never undoes or
redoes a display or HDR change from the user's own markers; the logs (`LUXACRIS_LOG_DIR`, which the
launchers' startup-error log follows too, `LUXACRIS_OVERLAY_LOG`); Fit to this GPU's cache
(`LUXACRIS_GPU_FIT_CACHE`); and `TEMP` (`%TEMP%\LuxAcris`: the shader texts, mpv's compiled programs,
Your shaders' files). The installed player uses a private settings folder throughout the check, including the online handoff.
`LOCALAPPDATA` stays in place (the uninstaller removes the real
`%LOCALAPPDATA%\LuxAcris\Updates`, which check_installer copies first and puts back file by file: a Lux
Acris running meanwhile holds the yt-dlp and Deno it uses open, and those stay where they match the copy; a
file it cannot put back is named, and the copy is kept for the next check to restore first). locked_run pauses it while a video player is in front, as it does the package check:
a pause during an install suspends the installer, whose 120 s limit then ends it half done, and the
check uninstalls and fails; run it again (after removing what it names, if it left any). With `--online` it also tests a real YouTube
handoff: the probe starts the installed browser player, on screen and with sound, and plays a video (it
needs a yt-dlp the installed player finds, such as one on PATH, since the installer ships none). On a PC
someone is working on, run it without `--online`; run the online probe yourself when you want it. It also
tests persistent native-message framing; that the install lists exactly the files it put in the folder
(`installed-files.txt`, [docs/dev/names.md](docs/dev/names.md#installer-safety)); upgrading while the player is
hidden, where the upgrade removes the files the earlier install listed (the check adds files a newer build
dropped to that list) and keeps a user's own file (the check puts one in `_internal`, unlisted); and a complete
uninstall: the check removes its own files, waits up to 120 s for every process running from the QA folder's
`TEMP` (Inno's copy of the uninstaller, which removes the rest after the uninstaller has returned, or a Setup
that a timed-out install left), and the install folder must then be gone: the report names what is left in
it, what still runs, and any step that failed. It restores the update cache and writes its report even if an earlier step failed. Its first install goes into a
folder Setup creates (Inno removes the install folder at the uninstall only then): an empty one is removed
first, and one holding what an earlier check left stops it, named, to uninstall or remove first. It starts `LuxAcris.exe --self-check` from another
folder to prove the local launcher reaches the core's local player. Add
`--with-openwith` to also install the local player's "Open with" registration
(per-user registry) and check that deselecting it and uninstalling remove it
without touching default apps. Windows may keep its own record of the new handler
(`ApplicationAssociationToasts`) and show a one-time "new app" prompt; those
values belong to Windows and stay. The developer's update cache is restored afterwards. It refuses to run
over an existing non-QA installation. Reports are written to `.cache/installer-qa`.

Before a release, run the routine, real-GPU and hidden-desktop Python suites in full
(`scripts/test_tiers.py --integration --hidden-desktop --release`, no `--impact`), the
browser-control tests, `--package-check` on the installed copy and
`check_installer.py` (with `--with-openwith`) on the built installer, and record
their results with the release ([docs/dev/release.md](docs/dev/release.md), the checklist). Step 5 runs the release extension zip against local pages and a private copy of this build's frozen player.
It also covers the by-hand checks with the installed player.

## Sign and publish an mpv update

An mpv build reaches installed players without a new installer through one signed manifest
([docs/dev/mpv-updates.md](docs/dev/mpv-updates.md) has the format and what the players check).
Nothing in the repository uploads anything: publishing is a manual step. Until `MANIFEST_URL` and
`PUBLIC_KEYS` in `luxacris/mpv_updates.py` are set and shipped in an installer, players do not check.

Once, on an offline machine or medium:

```powershell
.\.venv\Scripts\python.exe scripts/mpv_update.py keygen --out <offline drive>\keys\luxacris-mpv-update.pem
```

It refuses a path inside a repository, never overwrites a key, asks for a passphrase and prints
only the public key. Put that in `PUBLIC_KEYS`, set `MANIFEST_URL` to the manifest's address, and
ship both in an installer. The private key never enters the repository.

For each build:

1. Build it ([The player's mpv build](#the-players-mpv-build): `build-mpv.sh` into `.tools\mpv-patched`;
   only such a build is taken) and archive it with its sources:
   `python scripts/io_guard.py archive-mpv-patched -- python scripts/archive_runtime.py mpv-patched`
   copies it to the runtime archive's `mpv-patched\<build>\` (`LUXACRIS_RUNTIME_ARCHIVE`) with SHA-256
   digests; it never overwrites.
2. Validate it like a release: `scripts/test_tiers.py --integration --hidden-desktop` under
   `scripts/locked_run.py`, the plugin cost spot checks and a picture comparison of the shaders.
3. Pack it as the archive the players download, the whole build folder:
   `.\.venv\Scripts\python.exe scripts/mpv_update.py pack --build-folder .tools\mpv-patched --out dist\mpv-20261015.zip`
   (it stops on a folder that is not the player's own build, with the reason, and never overwrites).
4. Sign it. Signing runs the players' own smoke test, a GPU job, so run it under the GPU lock that keeps
   two GPU jobs apart (`scripts/locked_run.py`):

   ```powershell
   .\.venv\Scripts\python.exe scripts/locked_run.py --class probe mpv-sign -- .\.venv\Scripts\python.exe scripts/mpv_update.py sign `
       --key <offline drive>\keys\luxacris-mpv-update.pem --build 20261015 `
       --archive dist\mpv-20261015.zip --url <the archive on the manifest's host> --url <a mirror> `
       --min-app 1.0.0 --notice 'FFmpeg DASH demuxer fix (CVE-…)' --out dist\mpv-update.json
   ```

   It unpacks the whole build, stops unless the players would take it (the player's own build `--build`,
   every patch mark), reads the version from `mpv --version`, runs the
   smoke test, signs, and checks the result with the key's public half. The manifest's
   `sequence` is the signing time (`--sequence` overrides it): every new manifest needs a higher
   one, since players refuse one older than the newest they have seen. The manifest is dated:
   `issued` is the signing time and `expires` 30 days later (`--days`, 1 to 90; 30 is chosen, not
   measured: four weekly checks between signings, and an old manifest that the manifest's host, or a
   network in between, keeps serving is refused 30 days after it was signed). Players refuse an
   expired one, so renew the manifest before it expires (below), or every player says the manifest
   expired and stops updating mpv (the mpv it has keeps running).
   Sign on a PC whose clock is set from the network (Windows time sync on), and check the printed
   `issued` against real UTC before publishing: players that took a manifest
   dated ahead refuse every correctly dated one until real time passes that date, and re-signing
   cannot repair it. Add `--previous <the manifest published now>`: signing then stops, before the
   smoke test, unless the new `issued` and `sequence` are later than the published one's (a clock
   behind it; a clock ahead of real time cannot be seen without a time source, which the offline
   signing PC lacks). To withdraw a build, sign
   a newer manifest that names an earlier build (players already past it keep theirs, but stop
   nothing; to stop a bad build, sign a newer fixed build).
5. Check it as the players will: `python scripts/mpv_update.py verify dist\mpv-update.json
   --previous <the manifest published now>` (with the app's `PUBLIC_KEYS`; it refuses an expired
   manifest, one dated ahead of this PC's clock, and one not later than the published one, with the
   reason).
6. Publish the archive on the manifest's host and the mirror, then replace the manifest at `MANIFEST_URL`.
   Record the build, its digest and the reason with the release records, where the archive stays too.

Before the published manifest expires, renew it: the same build signed again with new dates. It needs
neither the archive nor the smoke test (no GPU job):

```powershell
.\.venv\Scripts\python.exe scripts/mpv_update.py renew --key <offline drive>\keys\luxacris-mpv-update.pem `
    --previous <the manifest published now> --out dist\mpv-update.json
```

It keeps every field of the published manifest but the dates and the sequence: `issued` is the signing
time, `expires` 30 days later (`--days`), and the sequence the signing time (`--sequence` overrides it).
It stops, writing nothing, unless the published manifest is signed with this key or the app's
`PUBLIC_KEYS`, and unless the new `issued` and sequence are later than the published one's; before the
key, `renew` and `sign` refuse a `--sequence` outside 1 to 2^53 and an `--out` that is the `--previous`
file (by any name). An expired manifest is renewed the same way. The clock rules of step 4 hold; check it
and publish it as in steps 5 and 6 (only the manifest changes).

A later installer that bundles the same or a newer build supersedes the update on every PC.

### How a player validates an update

Before anything runs, a player checks the manifest's signature and fields, that it has not expired
and is not dated ahead of the player's clock, that neither its `issued` date nor its `sequence` is
older than one it has accepted, the hosts (redirects included), the archive's size and SHA-256,
each extracted file's SHA-256, that the files are the player's own whole build with every patch mark
(`luxacris/mpv_build.py`), and a smoke test in a window that is never shown, at below-normal
priority (`mpv --version` names the signed version; one second of a synthetic clip through
gpu-next with Deband, Sharpen and Dither, exit code 0, no error line in mpv's log, every shader's
passes ran). Only then is the build staged, with its signed manifest; it runs from the next
start, when the manifest and the files are checked again, and only for the player version that
staged it. A start counts as good at the first frame; a build that does not get there falls back
to the installer's mpv at once, and two such starts set it aside. Details: [docs/dev/mpv-updates.md](docs/dev/mpv-updates.md).
