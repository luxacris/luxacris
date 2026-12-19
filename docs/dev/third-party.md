# Third-party components and attribution

Everything from outside the project that the installer, the frozen player and the browser
extension carry: version, licence (SPDX), where its licence text ships, and the attribution it
asks for. Also: which tracked pictures show third-party content (the deck's, one open film) and the gaps the build
leaves open. A factual inventory, **not legal advice**.

Taken from the source tree and from a frozen build (its
`dist/bundle/LuxAcris`, `build-info.json` and PyInstaller's table of frozen modules), which holds only
the `mdi6` icon font files, no Qt Virtual Keyboard file, and the GPL source offer in `Licenses/`. Our
own licences are in `REUSE.toml`, `NOTICE` and the README's "Licence"; this page does not decide
them. The corresponding source of mpv with its libraries, and of Qt, PySide6 with shiboken6, and
the PyInstaller bootloader, is kept and published with each release ([Source offer](#source-offer)).

## How the build carries the texts

`scripts/build_installer.py` writes `Licenses/` in the install folder (`bundle_licenses`):
- each frozen distribution's own licence files (`LICENSED_PACKAGES`) into `Licenses/<distribution>/`:
  the wheel's declared licence files (its metadata's `License-File` entries, AUTHORS files among
  them), everything in its `.dist-info/licenses/`, and the `.dist-info` files named for a licence,
  copying text, notice, authors or copyright; never code or a compiled cache (`licence_files`). A
  declared file that is missing stops the build;
- Python's `LICENSE.txt` from the Python the core is frozen with;
- the third-party texts kept in the repository (`LICENSES`): `installer/licenses/`, byte for byte
  as downloaded and never edited (`-text` in `.gitattributes`), and Material Design Icons' licence
  beside the extension's icons; `installer/licenses/SOURCES.json` names each file's source URL
  (the release shipped, where the source has releases) and SHA-256. The build copies them with no
  network and stops when a byte differs. Two texts there are made, not downloaded. One is `Qt-third-party.txt`,
  Qt's attributions for the third-party code inside the Qt and shiboken6 DLLs and plugins shipped (each
  part's version, use, licence, copyright and licence text), which `scripts/qt_third_party.py` makes from the
  `qt_attribution.json` files of the Qt archives the source offer keeps (checked against
  `installer/offer-sources.json`; read, never extracted). SOURCES.json pins it under `made`. Its list of
  parts (`SHIPPED`) follows the frozen modules and plugins; an entry shipped under the same licence and
  copyright as one of them is named in its section (`SAME_AS`; the script checks the copyright lines and the
  licence text), and every other entry is listed as left out (`LEFT_OUT`), so a part a new Qt adds stops the
  script until it is sorted; after a Qt update, run the
  script with the offer's store holding the new archives and pin the SHA-256 it prints (`--check` compares
  instead). The other is the licence terms of the Microsoft Visual C++ 2015 - 2022 Runtime,
  `Microsoft-VC-Runtime-2015-2022-License.txt`: Microsoft publishes them as a Word document, which About could not
  show, so `scripts/microsoft_runtime_terms.py` makes plain text of it: Microsoft's words unchanged, each paragraph
  on a line of its own with the number or bullet Word gives it, a tab as a space. The
  document is kept beside it, byte for byte (SOURCES.json, `originals`); `Licenses/` does not carry
  it, and the source archives hold it with the rest of the tree: `Visual-C-Runtime-2015-2022-License-1.docx`,
  downloaded once on 2026-11-29 from
  `https://visualstudio.microsoft.com/wp-content/uploads/2021/09/Visual-C-Runtime-2015-2022-License-1.docx`, the
  file `https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/` shows; after a new document, keep it
  under the name the script reads with its URL and SHA-256 in `originals`, run the script and pin the SHA-256
  it prints under `made` (`--check` compares instead);
- Inno Setup's `license.txt` from the folder of the `ISCC.exe` that compiles the installer;
- our own `LuxAcris-LICENSE.txt` (the GPL), `LuxAcris-NOTICE.txt`, `LuxAcris-Apache-2.0.txt`,
  `LuxAcris-CC-BY-4.0.txt` and `LuxAcris-Logo.txt` (from `LICENSE`, `NOTICE` and `LICENSES/`), and
  `THIRD-PARTY-NOTICES.txt`,
  which names every component below with its licence and its file;
- the GPL source offer `LuxAcris-SOURCE-OFFER.txt` (see [Source offer](#source-offer)).

Both players show this folder: right-click **About** lists every file in it, the source offer first, and
shows each text (`luxacris.about`; a run from source lists `LICENSE`, `NOTICE` and `LICENSES/`).

The extension's folder carries its own texts wherever it ships, so the folder a browser loads holds each
licence its files name: `LICENSES/<id>.txt` for each (the GPL, version 3 or later and version 3 only,
Apache-2.0, CC BY 4.0, the logo's terms) and `NOTICE`, written into it by the installer
(`write_extension_licences`, into `edge-extension/` in the install folder), the release's extension zip
(`extension/`) and the Firefox build, from one list (`scripts/extension_licences.py`); the icons' own licence
is `icons/LICENSE.txt` beside them. A file of the extension's own at one of those paths stops the build.

`check_licensed_versions` stops a build whose Python, PySide6/Qt or QtAwesome is not the version
the pinned texts cover (`PYTHON_VERSION`, `QT_VERSION`, `QTAWESOME_VERSION`), or whose QtAwesome
lacks the font shipped (`QTAWESOME_FONTS`). It also stops one whose PyInstaller is not
`pyproject.toml`'s pin (6.22.3), whose own QtGui and qtawesome hooks the build's replace.

**Left out of the freeze** (the build stops when its file list holds one,
`left_out`):
- **Qt Virtual Keyboard** (GPL-3.0-only, not under the LGPL). The player never uses it: no module
  sets an input method or imports Qt Quick or Qml, and Qt on Windows keeps its own input context
  (`tests/test_icon_font.py` checks that a player process has none of its DLLs loaded). Its only way
  in was its plugin `platforminputcontexts/qtvirtualkeyboardplugin.dll`, which PyInstaller's QtGui
  hook collects with QtGui's plugin types. `installer/pyinstaller-hooks/hook-PySide6.QtGui.py`
  replaces that hook (`--additional-hooks-dir`; user hooks take precedence) with the same call
  minus that plugin. PyInstaller's own Qt helpers and import scanner, run without a build, show
  what goes with it: `Qt6VirtualKeyboard.dll`, `Qt6Quick.dll`, `Qt6Qml.dll`, `Qt6QmlMeta.dll`,
  `Qt6QmlModels.dll`, `Qt6QmlWorkerScript.dll` and `Qt6OpenGL.dll`, 14.8 MiB (of 19 DLLs from the
  PySide6 folder, 47.9 MiB; 12 stay). The Qt part is then LGPL only. In a development run
  `Qt6OpenGL.dll` is loaded too, by qtpy's guarded optional import of `PySide6.QtOpenGL`, which the
  freeze already excluded (`UNUSED_MODULES`). The local player's UI tests in one process (140)
  load none of Qt Virtual Keyboard, Qt Quick or Qml, and only the `mdi6` icon font.
- **Qt PDF and Mesa's software OpenGL.** The player opens no PDF and reads its pictures by
  their suffix (SVG, ICO, the seek thumbnails' JPEG); its widgets draw without OpenGL, and mpv
  renders in a process of its own, so the player makes no OpenGL context, the only thing Qt loads
  `opengl32sw.dll` for (on a machine whose GPU driver has no OpenGL). PyInstaller's QtGui hook collects the image format
  plugin `imageformats/qpdf.dll`, which pulls in `Qt6Pdf.dll` (PDFium inside), and its PySide6
  hook collects `opengl32sw.dll` (Mesa, MIT). The build's QtGui hook leaves the plugin out, and
  `installer/pyinstaller-hooks/hook-PySide6.py` replaces the PySide6 hook with the same calls minus
  that DLL: 24.1 MiB fewer (`Qt6Pdf.dll` 4.4 MiB, `qpdf.dll` 41 KiB, `opengl32sw.dll` 19.7 MiB, the
  bundle of 2026-11-02), and Qt WebEngine's source archive (553 MiB) is no longer part of the offer.
  `tests/test_installer_build.py` shows a window off-screen in a process of its own, draws the
  player's pictures, and finds none of the three loaded, nor any OpenGL.
- **QtAwesome's eleven unused fonts.** The player draws only Material Design Icons 6
  (`luxacris/icons.py`). PyInstaller's own qtawesome hook takes all of QtAwesome's data
  (`collect_data_files('qtawesome')`, and it runs because the player imports qtawesome);
  `installer/pyinstaller-hooks/hook-qtawesome.py` replaces it with one that takes that font and
  its charmap alone: 1.5 MB in place of 6.1 MB, and four licence files fewer (Font Awesome 5 and
  6, Codicons, Phosphor). The three hooks run without a build in `tests/test_installer_build.py`:
  PyInstaller's take twelve fonts, the keyboard and PDF plugins and the software OpenGL, the build's
  only those two font files and none of the rest. `luxacris/icons.py` loads the font into the application only
  (QtAwesome's `IconicFont` given the font's folder, which reads the file and calls
  `QFontDatabase.addApplicationFontFromData`): no player copies a font into the user's font folder,
  adds one to the Windows session or writes a Fonts registry value. `qtawesome.icon` would load all
  twelve fonts and, on Windows, first copy them into `%LOCALAPPDATA%\Microsoft\Windows\Fonts`, add
  them to the session (`AddFontResourceW`) and name them under
  `HKCU\Software\Microsoft\Windows NT\CurrentVersion\Fonts` (`IconicFont._install_fonts`),
  which fails without `WINDIR`; no player module calls it. The font is built with QtAwesome's
  `QTA_FORCE_SYSTEM_FONTS_LOAD` taken away for that moment (set, it would read the font from Windows'
  font folder, where it is not). `tests/test_icon_font.py` makes and draws
  both players' windows with those three redirected and recorded: nothing is copied, added or
  opened. Neither the installer nor the uninstaller touches fonts: no released build installed any,
  and the copies QtAwesome leaves (a development run, or another program that uses it) are its own
  files under its own names, the same whichever program placed them, so none can be shown to be
  ours. `tests/test_installer_build.py` checks the kept texts
against their SHA-256, that every file and folder in `Licenses/` is named by the notice, and that
every frozen distribution's licence ships.

## Shipped in the installer

| Component | Version | Licence (SPDX) | Licence text in `Licenses/` | Attribution asked for |
|---|---|---|---|---|
| Python runtime (`python312.dll`, stdlib, `.pyd` modules) | 3.12.10, python.org's Windows build | PSF-2.0 | `Python-LICENSE.txt` (with the Windows build's conditions for Microsoft Distributable Code) | the PSF licence's copyright notice: in the file |
| Libraries in Python's Windows build: OpenSSL 3 (`libcrypto-3.dll`, `libssl-3.dll`), libffi (`libffi-8.dll`), expat (`pyexpat`), zlib, libmpdec (`_decimal`), bzip2 (`_bz2`), liblzma (`_lzma`) | as built into 3.12.10 | Apache-2.0 (OpenSSL), MIT (libffi, expat), Zlib, BSD-2-Clause (libmpdec), bzip2-1.0.6, 0BSD/public domain (xz) | `Python-Doc-license.rst` (CPython `Doc/license.rst` at v3.12.10: "Licenses and Acknowledgements for Incorporated Software"), `Python-LICENSE.txt`, `Apache-2.0.txt` | copyright notices: in those files |
| PySide6, PySide6_Essentials, PySide6_Addons, shiboken6, with the Qt 6 DLLs and plugins under `_internal/PySide6` (Qt Virtual Keyboard left out) | 6.11.2 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only (the wheels' metadata) | `Qt-LGPL-3.0-only.txt` (qtbase v6.11.2 `LICENSES/`), the GPL v3 as `LuxAcris-LICENSE.txt`, the wheels' own files in `Licenses/PySide6*/` and `shiboken6/` (only `LicenseRef-Qt-Commercial.txt`); the third-party code inside the Qt and shiboken6 DLLs and plugins (FreeType, HarfBuzz, libjpeg, libpng, libtiff, libwebp, PCRE2, zlib, Python's code in shiboken6 and others): `Qt-third-party.txt` | the LGPL's terms: the notice says the Qt DLLs are separate and replaceable |
| QtAwesome | 1.4.2 | MIT | `Licenses/QtAwesome/` | copyright notice: in the file |
| Material Design Icons font (QtAwesome `mdi6`, every glyph the player draws; the only QtAwesome font shipped) | 6.9.96 | Apache-2.0 (Pictogrammers Free License) | `MaterialDesignIcons-LICENSE.txt` (the repository's `edge-extension/icons/LICENSE.txt`, the same text as the upstream `LICENSE` at v6.9.96), `Apache-2.0.txt` | none beyond the licence |
| QtPy | 2.4.3 | MIT | `Licenses/QtPy/` (`LICENSE.txt`, and `AUTHORS.md`, which it points to) | in the files |
| packaging (QtPy's dependency, frozen) | 26.3 | Apache-2.0 OR BSD-2-Clause | `Licenses/packaging/` | in the files |
| pycryptodomex | 3.23.0 | BSD-2-Clause AND Unlicense (its `LICENSE.rst`: public domain for the PyCrypto parts) | `Licenses/pycryptodomex/` (`LICENSE.rst`, and `AUTHORS.rst`, the authors it names) | in the files |
| PyInstaller: the bootloader and its loader modules | 6.22.3 | GPL-2.0-or-later WITH Bootloader-exception | `PyInstaller-COPYING.txt` | — |
| PyInstaller: the run-time hooks (`pyi_rth_*`) and `_pyi_rth_utils` | 6.22.3 | Apache-2.0 (its `COPYING.txt`, "Run-time Hooks") | `PyInstaller-COPYING.txt`, `Apache-2.0.txt` | — |
| mpv (`.tools/mpv/mpv.exe`, from `.tools/mpv-patched`) | the Lux Acris build 20261227: mpv e470f8986e (v0.41.0-1087; the build reports v0.41.0-1108-gd5ba1d0eb, its patches committed on it) with `installer/mpv-patches/0001-vo_gpu_next-add-sub-ass-color-space.patch`, `0002-vo-list-up-to-128-passes-per-frame.patch` (`vo-passes` lists up to 128 passes of a frame, upstream 64), `0003-vo_gpu_next-add-glsl-shaders-disabled.patch` (the property `glsl-shaders-disabled`: the user shaders libplacebo disabled), `0004-vo_gpu_next-frame-parameters-for-hooks.patch` (a user shader's DYNAMIC parameters `frame_id`, `frame_resets`, `frame_redraw`, `frame_repeat`, `frame_still`, `frame_paused`, `frame_vsyncs`, `frame_duration` and `frame_phase` are filled in with the frame's), `0005-vo_gpu_next-next-frame-for-hooks.patch` (where a user shader reads the next frame, the frame queue maps it beside the image, a hardware-decoded one in a second slot), `0006-vo_gpu_next-screenshot-target-can-be-copied.patch` (a screenshot's target can be copied, so libplacebo can blend subtitles on it as on screen), `0007-demux-dovi_split-el-packets-at-the-bl-positions.patch` (on a Dolby Vision profile 7 video, the enhancement layer's packets carry the base layer's file positions, so a subtitle or audio track picked during play gets its packets at once) and `0008-vo_gpu_next-frames-ahead-for-hooks.patch` (where a user shader reads frames after the next one, the frame queue maps as many beside the image, up to four frames at a time, hardware-decoded ones and a Dolby Vision enhancement layer in slots of their own, and the player hands the video output as many frames ahead of the image, from the first frame after a start or a seek on; a fixed pool of hardware frames is made when decoding starts, and mpv's log warns when such a shader, loaded later, needs more than it holds), `0009-sd_lavc-pgs-palettes-with-the-video-s-matrix.patch` (a Blu-ray subtitle track's decoder is given the video's colour matrix: from the video stream's container until the first picture is decoded, where the container has one, then the decoded picture's; Dolby Vision and BT.2100 as BT.2020), `0010-vo_gpu_next-image-subs-scale.patch` (the options `image-subs-scale`, a libplacebo filter preset, unset as upstream, and `image-subs-scale-antiring`: image subtitles drawn on screen and enlarged are scaled with that filter, each part with the transparent margin around it into a 16-bit texture of its drawn size and that margin, drawn with the margin (where the filter's fade spills past the bitmap), again when the subtitles change, where upstream samples them once, bilinear, as it draws them; parts drawn smaller, subtitles blended into the video (`blend-subtitles`), and filters reading more than 4 pixels around each one keep upstream's tap; the margin around their bitmaps 4 transparent pixels, upstream 1) and `0011-vo_gpu_next-frames-ahead-of-the-frames-ahead.patch` (where a shader reads frames ahead at the output stage and shaders before it read frames ahead at a plane's stage, mpv maps the frames after those too, up to 3 after the image, so each frame ahead is rendered with its own frames ahead; mpv's log says so), `0012-vo_gpu_next-overlays-uploaded-only-when-they-change.patch` (a subtitle or OSD texture is uploaded only when its bitmaps change, where upstream uploads it at every frame) and `0013-vo-passes-read-without-waiting-for-the-vo.patch` (while `vo-passes` was read in the last 5 s, the video output copies its timings after each frame it draws, and a read within 5 s of the one before takes that copy without waiting for the video output's thread; a first read, or one after a longer gap, waits as upstream) and `0014-placebo-log-level-follows-mpv-s.patch` (libplacebo's log level follows mpv's at each frame the video output draws: upstream sets it once when the output starts, so a level a client asks for later, as the player's `request_log_messages`, never reached libplacebo's messages), `0015-vo_gpu_next-next-frame-rendered-ahead.patch` (the option `--next-frame-ahead`: with frames synced to the display, the next frame rendered ahead through libplacebo's `next_ahead`, one frame more mapped at a time, its work issued before the queue frees frames), `0016-vo_gpu_next-hdr-offsets-and-trims.patch` (the options `--hdr-offsets` and `--hdr-trims`, off by default; Dolby Vision off clears its offsets and trims too), `0017-vo_gpu_next-hdr-remaining-levels.patch` (the options `--hdr-scene-black`, `--hdr-source-gamut` and `--hdr-static-levels`, off by default; Dolby Vision off clears those levels too; under `--vo=gpu` they stay off and mpv's log says so), `0018-player-hdr-scene-ahead.patch` (the option `--hdr-scene-ahead`, off by default, and `--hdr-scene-ahead-time`: for a PQ video without dynamic metadata of its own, a thread opens the file a second time, decodes it with Direct3D 11 up to that many seconds and 3 more ahead of what is shown (5 by default), measures each frame with libplacebo's peak detection on its own device, finds the cuts from the change between small pictures of successive frames, and gives each frame its scene's highest peak and mean average from the scene's start to that many seconds after the frame, smoothed within the scene, from the first cut found on, in place of the peak detection on the frames shown; off, and says why in the log and in the property `hdr-scene-ahead-state`, under another `--vo` than `gpu-next`, `--hdr-compute-peak=no`, backward playback, `--lavfi-complex`, a video that is not a file on a local disk, a stream, a timeline, a video that is not PQ, carries Dolby Vision or HDR10+ metadata, cannot be decoded with Direct3D 11 or is not 4:2:0 at 8 or 10 bits, when decoding ahead cannot keep up with playback, and when the frames' times do not match the measured ones), `0019-vo_gpu_next-encoding-output.patch` (the video output `gpu-next-lavc` for encode mode, `--o`: `gpu-next`'s renderer with an encoder in the display's place, on a Vulkan device without a window; the picture is rendered at the size `--gpu-next-lavc-w` and `--gpu-next-lavc-h` give, converted on the GPU to the form `--gpu-next-lavc-format` names (`rgba64`, `yuv420p10` or `p010`) and read back; the file carries the target's primaries and transfer and, for an HDR target, HDR10 static metadata from the target's gamut and peak; a picture a source frame, or with display sync at `--display-fps-override` a picture a refresh of that rate, to the last frame's end and `--gpu-next-lavc-drain` seconds more; `--untimed` keeps the frames ahead for it, a file with sound ends when its last picture is drawn, and mpv exits with 3 when the file was not written whole), `0020-player-set-options-in-one-renderer-update.patch` (the command `set-options`: the renderer's options of a map set together, all or none of them, one it refuses (not the renderer's, or a value it does not take) leaving every one as it was and named in the JSON IPC answer; the renderer takes new values of its options only at the update mpv's core sends after a command, which the core waits for, not at each picture it draws, so the options one command sets reach it together and no picture is drawn with part of them), `0023-player-screenshot-options-of-its-own.patch` (the screenshot commands' third argument, `options`: a map of the renderer's options (as `set-options` takes) that one screenshot renders with, from a render state of its own: the window keeps its options, colour profile and frames, and the screenshot runs the window's shaders for the frame shown (one that keeps state after the colour conversion, not keyed by the frame, can record it); one it cannot take (not the renderer's, one the screenshot's render has no place for: the colour profile's options, `image-lut`, `glsl-shader-opts`, or a shader the window does not run) refuses the screenshot; such a screenshot is that render, by a video output that renders it (`gpu-next`), or none, and the command's result says why none was taken (`reason`, `refused`); a toggle of `each-frame` turning it on takes its options first (a refused one leaves it off), one turning it off reads none; every screenshot asks libplacebo to keep the detected peak (0030)), on libplacebo c42968d8 (v7.360.0-132, API 372; the build reports v7.360.0-163-g6dd29b6fd, its patches committed on it) with `installer/mpv-patches/libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch` (the HDR frame average weighted by picture area: mpv's tone mapping differs from upstream mpv's on HDR pictures with black areas), `libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch` (no black point compensation from a PQ video to a PQ output whose black is at or below the video's: on such an output a scene below the target's peak is left as it is by every tone curve, where upstream mpv's maps the video's black to the output's and runs the curve; other outputs as upstream's), `libplacebo-0003-shaders-custom_mpv-transfer-helpers-only-when-used.patch` (a user shader's pass defines the `linearize`/`delinearize` helpers only when its text names them, so its text no longer follows the output's colour space), `libplacebo-0004-d3d11-skip-timer-results-that-end-before-they-start.patch` (a Direct3D 11 pass timing whose end reads before its start is skipped instead of read as about 2^56 ns), `libplacebo-0005-dovi-enhancement-layer-codes-as-full-range.patch` (a Dolby Vision enhancement layer's codes on the scale of its NLQ offset, full range, and a residual within float rounding of zero taken as zero: the composed picture of a profile 7 FEL title differs from upstream mpv's), `libplacebo-0006-shaders-colorspace-static-peak-from-maxcll.patch` (with only HDR10 static metadata, a PQ video's MaxCLL below its mastering peak, and not below its MaxFALL, is the tone curve's peak: such a video's tone mapping differs from upstream mpv's with peak detection off), `libplacebo-0007-renderer-hook-outputs-with-declared-components.patch` (the option `compact_hook_fbos`, off unless set: hook outputs with the components their shaders declare; where the player sets it: [design 11.9](../local-player-design.md#119-vulkan-by-default)), `libplacebo-0008-renderer-output-stages-in-32-bit-float.patch` (the option `output_fbos_float32`, off unless set: the frames the mixer keeps and the `PRE_OUTPUT` and `OUTPUT` stages in 32-bit float), `libplacebo-0009-shaders-custom_mpv-frame-signature.patch` (a user shader reads the frame's signature, `frame_signature`), `libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch` (the option `peak_gpu_smoothing`, off unless set: HDR peak detection's results kept on the GPU, so no frame waits for them to be read back, their smoothing run after the detection wherever it ran, before the main scaler where that scaler enlarges the video in a pass of its own; the picture as without it within rounding; the player sets it: [design 8](../local-player-design.md#8-hdr--dolby-vision-display-output)), `libplacebo-0011-d3d11-buffer-poll.patch` (Direct3D 11 buffers can be polled, so a read-back waits only when its data is not there yet), `libplacebo-0012-shaders-custom_mpv-persist.patch` (`//!PERSIST`: a user shader pass binds its own output for the frame before), `libplacebo-0013-shaders-custom_mpv-next-frame.patch` (a user shader pass at a plane's stage binds the same plane of the next frame, `NEXT_<plane>`), `libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch` (the option `overlays_sdr_blend`, off unless set: on a PQ output, subtitles and the OSD blended with the picture in gamma 2.2 relative to their white, as on an SDR output; the player sets it unless `LUXACRIS_SUBTITLES_AS_ON_SDR=0`, with Direct3D 11 and with Vulkan where 0020 lets the output be copied: [design 8](../local-player-design.md#8-hdr--dolby-vision-display-output)), `libplacebo-0015-shaders-custom_mpv-frames-ahead.patch` (a user shader pass at a plane's stage binds the same plane of the second and third frames after the image, `NEXT2_<plane>` and `NEXT3_<plane>`), `libplacebo-0016-renderer-frames-ahead-at-the-output-stage.patch` (a user shader pass at `OUTPUT` binds the next three frames, `NEXT_OUTPUT` to `NEXT3_OUTPUT`, each rendered with the image's crop and rotation at the output's size without subtitles or peak detection of its own (and, without 0021, without user shaders), the tone curve as the frames before left it; rendered again for every screenshot and every picture drawn without the frame mixer, and in the mixer once for a picture shown on several refreshes until the picture or its subtitles change; none with an alpha channel, a target LUT, a 90° rotation, a distortion or rounded corners) and `libplacebo-0017-renderer-converted-hook-stage.patch` (the hook stage `CONVERTED`: after the colour conversion, before frame mixing and the frame's overlays, the signal of `PREOUTPUT`; the frame mixer keeps its result with the frame, so its passes run once per video frame rather than at every refresh), `installer/mpv-patches/libplacebo-0018-renderer-hook-stages-before-film-grain.patch` (the plane hook stages `RGB_PREGRAIN`, `LUMA_PREGRAIN` and `CHROMA_PREGRAIN`: on the decoded planes after debanding and before the film grain a stream asks for, AV1's or H.274's, which `RGB`, `LUMA` and `CHROMA` now follow; AV1's chroma grain is scaled by the decoded luma, also where a luma hook enlarges it), `installer/mpv-patches/libplacebo-0019-renderer-dovi-composed-hook-stage.patch` (the hook stage `DOVI_COMPOSED`: where a hook asks for it and a Dolby Vision full enhancement layer is attached, the picture with the layer (on every such frame; one the layer leaves unchanged is the base layer's), decoded and encoded again as BT.2020 Y'CbCr in limited range at the base layer's depth, in 32-bit float, at the whole frame's size (a crop applies after it), then decoded from there after the hooks with the picture adjustments; other frames as before), `installer/mpv-patches/libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch` (the Vulkan swapchain's images can be copied, `TRANSFER_SRC`, where the surface and the format allow it, so `overlays_sdr_blend` runs on Vulkan's output too; upstream they could not be), `installer/mpv-patches/libplacebo-0021-renderer-frames-ahead-through-hooks.patch` (0016's frames ahead rendered through the user shaders at the stages before the output stage, each with its own frame signature, so a pass sees the frame ahead as it sees that frame when it is the image; a plane stage's own frames ahead are those after the frame ahead, up to 3 after the image; the field `ahead_rendered` of the hooks' parameters says how many were rendered so) and `installer/mpv-patches/libplacebo-0022-custom-persist-keeps-frames-ahead.patch` (a `//!PERSIST` pass keeps one output more for each frame rendered ahead, so each frame, ahead or the image, binds the output for the frame just before it), `libplacebo-0023-gpu-a-recording-gpu.patch` (`pl_gpu_record_create`: a GPU that records the work given to it and issues it to the real one when asked, in order and in shares weighed by its passes' measured time, their pixels before one is measured), `libplacebo-0024-renderer-next-frame-rendered-ahead.patch` (`next_ahead` in the render parameters: the frame mixer renders the next frame's once-per-frame stages on a second renderer through a recording GPU and issues that work over the refreshes before the frame is shown; the frame takes the render where its parameters, target and output match, otherwise renders on arrival; `pl_renderer_issue_next` and `pl_renderer_flush_next`), `libplacebo-0025-dovi-offsets-and-trims.patch` (Dolby Vision's L3 offsets and L2 trims read from the RPU into `pl_hdr_metadata`, and, as the options `hdr_offsets` and `hdr_trims`, applied on the tone curve by our own rule: the offsets added to the dynamic peak and average, the trim for the output's peak interpolated in PQ between the nearest targets and the source's mastering peak, applied after the curve as slope, offset and power in the ASC CDL form with a saturation gain; not where the peak is detected), `libplacebo-0026-dovi-remaining-levels.patch` (Dolby Vision's L1 minimum, L9 source primaries, L6 static light levels and L8 trims with L10's target read into `pl_hdr_metadata`, and, as the options `hdr_scene_black`, `hdr_source_gamut` and `hdr_static_levels`, used as the tone curve's source black where it lies above the source's, the gamut mapping's source gamut (snapped within 0.001 to a standard set) and MaxCLL and MaxFALL where CIE Y is not read; an L8 replaces the L2 for the same target under `hdr_trims`), `libplacebo-0027-shaders-colorspace-trim-names-its-trims.patch` (the tone-mapping pass names the Dolby Vision trim in use with the title's trims it comes from: `trim for 800 nits (the 600 and 1000-nit trims)`, the trims' targets to three digits, an SDR output as the 100-nit display), `libplacebo-0028-shaders-colorspace-surround-correction.patch` (Room's correction for a viewing room brighter than the one the video was graded for (BT.2390's surround correction) inside the colour mapping of the image to a PQ output, after tone and gamut mapping, also where the image needs no other mapping, not on subtitles or the OSD, as the libplacebo options `surround_power` and `surround_peak` (off by default)) and `libplacebo-0029-shaders-colorspace-levels.patch` (Brightness, Contrast and Saturation inside the conversion of the image to the output, on an SDR output's signal at the conversion's end, on a PQ output in the colour mapping's linear light before the surround correction, also where the image needs no other mapping, not on subtitles or the OSD, as the libplacebo options `levels` and `levels_*` (off by default)), `libplacebo-0030-renderer-keep-detected-peak.patch` (`keep_detected_peak` in the render parameters: a render that needs no peak detection, such as a screenshot at the video's own HDR signal, maps its colours as after a reset from a state of its own and leaves the renderer's detected peak as it is, where upstream resets it and the frames after it start their smoothing again) and `libplacebo-0031-dispatch-fragment-coordinate-for-dithering.patch` (the window coordinate libplacebo's dither reads its matrix at, for blue noise and the ordered dithers, given to a raster pass as a value the draw interpolates over the corners of the rectangle it draws, transposed as the position is, where upstream reads `gl_FragCoord`, which on some GPUs costs most of the dither's time: the same coordinate, so the same pixels; a compute pass reads `gl_FragCoord` as before) and FFmpeg 939c2c733 (N-126918; the build reports N-126922-ga7d779158, its patches committed on it) with `installer/mpv-patches/ffmpeg-0001-h264-hwaccel-a-new-hardware-decoder-on-a-flush.patch` (on a flush, a seek or a file's start, H.264's Direct3D 11 hardware decoders make a new video decoder and its Vulkan one resets its video session, so the hardware keeps nothing of the pictures before the seek: upstream, the AMD RX 9070 XT repeated pictures for up to 16 frames after seeks to a keyframe that is not an IDR picture in films whose encoders reorder 4 frames; a flush with no picture decoded since the last one makes nothing new; where the decoder cannot be made new, the pictures after the flush fail, mpv decodes with its next method, and the player's Playback log says so) and `installer/mpv-patches/ffmpeg-0002-pgssubdec-palettes-with-the-video-s-matrix.patch` (the option `palette_colorspace` of the PGS decoder: its palettes converted with that matrix, BT.2020 over a UHD Blu-ray's video, where upstream converts every palette above 576 lines with BT.709's; unset, as upstream) and `installer/mpv-patches/ffmpeg-0003-d3d11va-submit-each-frame-s-decode-at-its-end.patch` (the Direct3D 11 decoders' work is submitted to the GPU at each frame's end, where upstream leaves it queued until the next submission, so the first draw of the frame waits for the decoder in its own time) and `installer/mpv-patches/ffmpeg-0004-amfenc-the-sizes-the-encoder-takes.patch` (AMD's encoders, refused at their start a picture outside the sizes the encoder reports for the GPU, name those sizes, where upstream gives the error's number alone), the revisions of shinchiro's mpv-winbuild-cmake 20260928 shipped before, libbluray 1.5.1 (a24f4fad) and libdvdread 7.1.1 (without libdvdcss); built by `installer/mpv-patches/build-mpv.sh` in MSYS2 UCRT64 (GCC 16.2), LuaJIT 2.1 | GPL-3.0-or-later as built: FFmpeg configured with `--enable-gpl --enable-version3`, with x264/x265, and mpv's `gpl` option | the GPL v3 as `LuxAcris-LICENSE.txt`, which covers mpv too; mpv's own `mpv-Copyright.txt`, `mpv-GPLv2.txt`, `mpv-LGPLv2.1.txt` (mpv at e470f8986e), and the same three beside it in `.tools/mpv/licenses/mpv/` | the notice names the build, its patches, the revisions and MSYS2; the source: [below](#the-corresponding-source-of-mpv) |
| The DLLs beside `mpv.exe` (96, and the Vulkan loader in `vulkan-loader\`, which mpv loads only where Windows has none; none of them Microsoft's: no `d3dcompiler_43.dll` ([Not shipped](#not-shipped)); no libdvdcss: an encrypted DVD needs the viewer's own), and the code linked or compiled into them without a DLL of its own: FFmpeg's (with its program `ffmpeg.exe`, of the same sources and licence), libplacebo's, libbluray's and libdvdread's (10 DLLs), built with it, libplacebo with fast_float, glad and the Vulkan headers compiled in, libbluray with libudfread; from 76 MSYS2 packages: libass, HarfBuzz, FreeType, FriBidi, fontconfig, dav1d, x264, x265, libvpx, SVT-AV1, libaom, libjxl, libwebp, zimg, Little CMS, shaderc, SPIRV-Cross, the Vulkan loader, LuaJIT, mujs, uchardet, libdvdnav, libarchive, OpenSSL (TLS; no GnuTLS), libcurl, libssh, SRT, Rubber Band, Speex, OpenAL Soft, libvpl, libva, SDL2, the GCC runtime and the rest; linked or compiled in: libbs2b, the MinGW-w64 runtime, parts of GCC's, libiconv's and SDL2's static libraries, and the NVIDIA (ffnvcodec), AMD (AMF), Vulkan, SPIR-V and VapourSynth headers (VapourSynth's library is the user's own, loaded at run time, not shipped) | each package and version in `.tools/mpv/msys2-packages.txt` (kept as `installer/mpv-patches/msys2-packages.txt`; `static` lines: the code with no DLL of its own) | each its own: GPL, LGPL or permissive | `.tools/mpv/licenses/<package>/` (with `.tools/mpv`, not in `Licenses/`): each package's texts as MSYS2 installs them, or, for those that install none, the licence files of its source; FFmpeg's, libplacebo's, libbluray's and libdvdread's own in `ffmpeg/`, `libplacebo/`, `libbluray/` and `libdvdread/`; pinned in `SHA256SUMS` | each library's own notice, in those texts |
| The Visual C++ runtime: `VCRUNTIME140.dll` and `VCRUNTIME140_1.dll` in `_internal`, `_internal/PySide6` and `_internal/shiboken6`, `MSVCP140.dll` in both of those, `MSVCP140_1.dll` and `MSVCP140_2.dll` in `_internal/PySide6`: all PySide6's and shiboken6's copies (the build copies PySide6's two over Python's own in `_internal`) | 14.44.35211 (Visual Studio 2022 17.14's) | Microsoft's, in the PySide6 and shiboken6 wheels: Microsoft's Distributable Code under the licence terms of Visual Studio 2022 (Microsoft's list of such files: `https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution`); those terms are not shipped ([Not shipped](#not-shipped)) | `Microsoft-VC-Runtime-2015-2022-License.txt`, the licence terms of the Microsoft Visual C++ 2015 - 2022 Runtime (an end-user licence, to install and use it: not the right to redistribute it) | the notice names the files, where they came from and those terms |
| Inno Setup: the setup program's stub and the uninstaller `unins000.exe` left in the install folder; `Default.isl` wording | 6.7.3 | LicenseRef-InnoSetup (permissive; commercial use allowed) | `InnoSetup-license.txt` | keep its notices in the binaries; an acknowledgement is appreciated, not required: in the notice |
| Browser extension's icons (`edge-extension/icons/*.png` but `app-*.png`) | MDI 6.9.96, rendered through QtAwesome 1.4.2 | Apache-2.0 | `edge-extension/icons/LICENSE.txt` and `README.md` beside them | none beyond the licence |

**Not third-party, for completeness.** The Breakout mark (`luxacris/assets`, the extension's
`app-*.png`, the launchers' icons, the wizard images) and the wordmark are the project's own,
drawn by `docs/brand/tools` and `scripts/app_icon.py`; the wordmark is outlines, no font. The
calibration clips (`luxacris/calibration`) are made from ffmpeg's `testsrc2` pattern. The extension's
scripts are our own code, each with its SPDX line (`GPL-3.0-or-later`, or the plugin's licence for
the processing scripts); it bundles no third-party JavaScript.

**Fonts.** The interface uses Segoe UI Variable and Segoe UI, Windows' own fonts: not shipped, no
licence needed. Subtitles use the fonts installed on the PC (mpv's libass). The only font file the
build carries is QtAwesome's Material Design Icons 6 above.

## Not shipped

Development only, never in the installer: `.tools/msys64` and `.tools/mpv-build` (the
toolchain and the build folder of the player's mpv), `.tools/ffmpeg` (BtbN, `--enable-gpl
--enable-version3`), `.tools/deno`, the development yt-dlp and yt-dlp-ejs
(the player ships none; the notice credits yt-dlp and Deno as "works with, not included"),
`node_modules/` (jsdom, test only), pytest and pytest-xdist, and Inno Setup's compiler itself.

**`d3dcompiler_43.dll`**, which shinchiro's mpv builds carry, is not shipped: mpv at e470f8986e
(`video/out/d3d11/ra_d3d11.c`) and libplacebo (`src/d3d11/gpu.c`) both load `d3dcompiler_47.dll` from System32
first on Windows 8.1 and later (then any `d3dcompiler_47.dll` on the search path, then `_46`, then `_43`), and
the installer needs Windows 10 (`MinVersion=10.0`), whose System32 always holds `d3dcompiler_47.dll`.

**Visual Studio 2022's licence terms**, under which the Visual C++ runtime DLLs are Microsoft's Distributable
Code, are not shipped: they come per edition, and the edition the PySide6 and shiboken6 wheels were built with
cannot be seen. The notice names them and Microsoft's list of distributable files; `Licenses/` carries the
runtime's own terms, an end-user licence, which gives no right to redistribute the DLLs.

## The corresponding source of mpv

What the GPL written offer (`source-offer`) points to, and each release publishes, for the shipped mpv build 20261227 (each archive's
SHA-256 as downloaded on 2026-10-18, libbluray's and libudfread's on 2026-10-20; GitHub and VideoLAN's GitLab
generate these archives from the commit; libdvdread's is its release archive, the one MSYS2's source package
holds). The build's
`corresponding-source.txt` (in `.tools/mpv`, pinned, kept as `installer/mpv-patches/corresponding-source.txt`)
lists every source archive below (and libplacebo's nuklear submodule) with its SHA-256 and URL; `scripts/archive_runtime.py mpv-patched` keeps a copy of
each in the runtime archive's `mpv-patched\<release>\source\`, with `installer\mpv-patches\` and
`luxacris\mpv_build.py` as the repository has them, so `build-mpv.sh` there runs (`LUXACRIS_RUNTIME_ARCHIVE`, by default
`%LOCALAPPDATA%\LuxAcris\runtime-archive`), with the build itself in
`installed\` (INSTALLER.md *The player's mpv build*). `scripts/build_release.py` stops a release when one of
them is missing there or differs (`mpv_sources`), and puts them, with `corresponding-source.txt`, in the release's
`LuxAcris-mpv-<build>-Source.zip` ([release.md](release.md#the-release-files)); the patches are in its source zip:

| Part | Source | SHA-256 |
|---|---|---|
| mpv e470f8986e7d544c7ccf526e987b9f869f0b5904 | `https://github.com/mpv-player/mpv/archive/e470f8986e7d544c7ccf526e987b9f869f0b5904.tar.gz` | `bf003177eb3f1b4976986715e860c9dbb7a7ef2c5bedaf9e2eb0cb37fadc5321` |
| the change to it | `installer/mpv-patches/0001-vo_gpu_next-add-sub-ass-color-space.patch` (in `Source/LuxAcris-source.zip`, applied with `git apply`) | `868453da0d70756150ce68125d00add79c30137939490416afe3ac1de52456f8` |
| the next change to it | `installer/mpv-patches/0002-vo-list-up-to-128-passes-per-frame.patch` (the same, applied after 0001) | `51e8b81ba3ea06929247839d53fd161cc08fa8a12ed5c02cace939a7fd9a286c` |
| the next change to it | `installer/mpv-patches/0003-vo_gpu_next-add-glsl-shaders-disabled.patch` (the same, applied after 0002) | `6026423d650cc827bbdd25f55fd4663ff44ac0a4bcf8d622170dc693b836b59b` |
| the next change to it | `installer/mpv-patches/0004-vo_gpu_next-frame-parameters-for-hooks.patch` (the same, applied after 0003) | `356d89c49148c57d774ddaef79102d35421404850af9ee968fb86d73ac17da83` |
| the next change to it | `installer/mpv-patches/0005-vo_gpu_next-next-frame-for-hooks.patch` (the same, applied after 0004) | `e8d0a0594784a23a0003508127b7b116abaa23d1c9929bd4d5b6946c7ef936b6` |
| the next change to it | `installer/mpv-patches/0006-vo_gpu_next-screenshot-target-can-be-copied.patch` (the same, applied after 0005) | `957dcca4780aacb79a98bdd990e823bac76581283794cc35145f2fa3d54effbe` |
| the next change to it | `installer/mpv-patches/0007-demux-dovi_split-el-packets-at-the-bl-positions.patch` (the same, applied after 0006) | `75c0ec75e2ce3e0deef7dcf2265e614ce41774f0618ded8a602bcaf1b8b4a5da` |
| the next change to it | `installer/mpv-patches/0008-vo_gpu_next-frames-ahead-for-hooks.patch` (the same, applied after 0007) | `804fad61431a9bd983f2e17fe8e55faa4e4f43a55e951876f41003db60032f68` |
| the next change to it | `installer/mpv-patches/0009-sd_lavc-pgs-palettes-with-the-video-s-matrix.patch` (the same, applied after 0008) | `5ec4444f52ee131f29dd68f696e68d3afcef037c7daa26e35e4ebc4bce5f479a` |
| the next change to it | `installer/mpv-patches/0010-vo_gpu_next-image-subs-scale.patch` (the same, applied after 0009) | `0775ba07f7cb2134ead181cc41e2fe537bd6ec9751b47b574f3c5b897637c511` |
| the next change to it | `installer/mpv-patches/0011-vo_gpu_next-frames-ahead-of-the-frames-ahead.patch` (the same, applied after 0010) | `a2bd8275de5c5b74c8fbfe7e0edb7474a0373a17f389a9b0a05e7e93d060bdba` |
| the next change to it | `installer/mpv-patches/0012-vo_gpu_next-overlays-uploaded-only-when-they-change.patch` (the same, applied after 0011) | `591890442ab3358eb27092eeadf7f28e2a66aeec2dcd8bb76b3d0556cf8305ae` |
| the next change to it | `installer/mpv-patches/0013-vo-passes-read-without-waiting-for-the-vo.patch` (the same, applied after 0012) | `dc751792a73dd53a8e65f315705ca0c2c8b4a0d0dc38ec229ca8e9572d13d4b2` |
| the next change to it | `installer/mpv-patches/0014-placebo-log-level-follows-mpv-s.patch` (the same, applied after 0013) | `8f23ed96931a51979b027a40e6fc813efb9ab19504041c34a1b4958f6d03e3ab` |
| the next change to it | `installer/mpv-patches/0015-vo_gpu_next-next-frame-rendered-ahead.patch` (the same, applied after 0014) | `f073c9c570cfc42a3aae6929cccca0a322c84cb42e6d86458611d1959ac36f3b` |
| the next change to it | `installer/mpv-patches/0016-vo_gpu_next-hdr-offsets-and-trims.patch` (the same, applied after 0015) | `5f03309e494ebfe1a172f90760c5e532a198def64f313f117c963656591dde6d` |
| the next change to it | `installer/mpv-patches/0017-vo_gpu_next-hdr-remaining-levels.patch` (the same, applied after 0016) | `6276303a82fe899933eb76501402adde9f355e9a8ee77231d27165ca0db4963c` |
| the next change to it | `installer/mpv-patches/0018-player-hdr-scene-ahead.patch` (the same, applied after 0017) | `4fd5faa346c836700197f6cc6f676f20f35ccfae7f959ecde080165aae4187a2` |
| the next change to it | `installer/mpv-patches/0019-vo_gpu_next-encoding-output.patch` (the same, applied after 0018) | `7f47d5ba703c185b9af59ebd03a0c1de864ceccdb6b4e4b837db3dbdbe530c90` |
| the next change to it | `installer/mpv-patches/0020-player-set-options-in-one-renderer-update.patch` (the same, applied after 0019) | `978522bc67eaf9501017ec3619e9f8aeb27ad9a1031046cf34fb3d807d19f1f5` |
| the next change to it | `installer/mpv-patches/0023-player-screenshot-options-of-its-own.patch` (the same, applied after 0020) | `874fd13ecc33db05675ae37727adf4745090817c061396d3b34e64d3d56c5415` |
| how it is built | `installer/mpv-patches/setup-msys2.sh` (the MSYS2 packages), `build-mpv.sh` (configure options of all five), `collect-sources.py` (licence texts, source record), `luxacris/mpv_build.py` (the check `build-mpv.sh` runs: the patches' marks and the build's layout) | the repository's |
| libplacebo c42968d8616a1d1c8ad5f4f1a8d6f5a9cb396e56 | `https://github.com/haasn/libplacebo/archive/c42968d8616a1d1c8ad5f4f1a8d6f5a9cb396e56.tar.gz`, with its submodules at the commits it pins (glad 73db193f, fast_float 97b54ca9, Vulkan-Headers 74d8a6cb, jinja 15206881, markupsafe 297fc8e3; GitHub's archive leaves them out) | `0b4bb07babd488eff24ec07c7e3714134fbc125c6212a38e4400e4a6aa9ed671` |
| the change to it | `installer/mpv-patches/libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch` (in `Source/LuxAcris-source.zip`, applied with `git apply`) | `45ce27d7a73f4b7ccf60c1ad6b78d4299979c24a90439c38361b77c9d0cf1b3e` |
| the next change to it | `installer/mpv-patches/libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch` (the same, applied after 0001) | `93063558917405eb61674ba94dc4a3d854ba3bfef6fd005b555346b20a187a75` |
| the next change to it | `installer/mpv-patches/libplacebo-0003-shaders-custom_mpv-transfer-helpers-only-when-used.patch` (the same, applied after 0002) | `40a4f0eb131a96220b0438cbdb97a8cbcfacbe849ab50e307711d4a93f453fec` |
| the next change to it | `installer/mpv-patches/libplacebo-0004-d3d11-skip-timer-results-that-end-before-they-start.patch` (the same, applied after 0003) | `74ece4eff0457d9f5f9b1eeaf68cda335e323ff490b3503c53f0ebdedc9e8175` |
| the next change to it | `installer/mpv-patches/libplacebo-0005-dovi-enhancement-layer-codes-as-full-range.patch` (the same, applied after 0004) | `d2e76476dc293dca835be1a97fee2f9754144beb46ae3fefe2ede35e2551a9cd` |
| the next change to it | `installer/mpv-patches/libplacebo-0006-shaders-colorspace-static-peak-from-maxcll.patch` (the same, applied after 0005) | `24f042baea5ba724a49c09376bb8dab8e1666469e3a42c20f3b5e8dd448f37e3` |
| the next change to it | `installer/mpv-patches/libplacebo-0007-renderer-hook-outputs-with-declared-components.patch` (the same, applied after 0006) | `7ea24763baa41ba67687c542b452430b67d21a5583ee3e24cc9d3200554780ed` |
| the next change to it | `installer/mpv-patches/libplacebo-0008-renderer-output-stages-in-32-bit-float.patch` (the same, applied after 0007) | `dbdfb3360d0027047ac0aa0f3d6f022bec24b830f5744bed7ee5f6f9da22ae42` |
| the next change to it | `installer/mpv-patches/libplacebo-0009-shaders-custom_mpv-frame-signature.patch` (the same, applied after 0008) | `9d40b167b7a488a9af4fe23b4dd66efc20a5c75c20aec2fcec6909bfe5d8cc01` |
| the next change to it | `installer/mpv-patches/libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch` (the same, applied after 0009) | `34f4bf27a4b8ef52ec08b39ef927bbca88c71d9fa9623b9733ac91d1788f0354` |
| the next change to it | `installer/mpv-patches/libplacebo-0011-d3d11-buffer-poll.patch` (the same, applied after 0010) | `1028884e98480ca27f4eb58d7f22ea7d2ee46760418314d2eceda9f9a9beecb3` |
| the next change to it | `installer/mpv-patches/libplacebo-0012-shaders-custom_mpv-persist.patch` (the same, applied after 0011) | `6656de85ba547341e529b3a2b15fafcf4090840efa4174ce9270c4aebd044f3f` |
| the next change to it | `installer/mpv-patches/libplacebo-0013-shaders-custom_mpv-next-frame.patch` (the same, applied after 0012) | `0dc8d52ba50eaec23e422339cc64f14705edc062c285d79f0cf5a91ff6af012a` |
| the next change to it | `installer/mpv-patches/libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch` (the same, applied after 0013) | `ec83cc14cd8d0d90b3ad39a70ecdc7f46180a2afeabba33f5ee0218a8b270db7` |
| the next change to it | `installer/mpv-patches/libplacebo-0015-shaders-custom_mpv-frames-ahead.patch` (the same, applied after 0014) | `af0e6f55f008e81615704cae7593b259196acda93a89f2a66c4c5e26e646d07d` |
| the next change to it | `installer/mpv-patches/libplacebo-0016-renderer-frames-ahead-at-the-output-stage.patch` (the same, applied after 0015) | `64fcb9ccfd4e94713f9ffe674bd0a10a386223f8885db36dd15690aee4dbda55` |
| the next change to it | `installer/mpv-patches/libplacebo-0017-renderer-converted-hook-stage.patch` (the same, applied after 0016) | `cd070ca924b89599d576829bc78f63af5749a02ceaaecafeb976532ca94f2933` |
| the next change to it | `installer/mpv-patches/libplacebo-0018-renderer-hook-stages-before-film-grain.patch` (the same, applied after 0017) | `f7338651f7b698250c3cb549976f3dc6acf6278b658694bf910f9094685e1536` |
| the next change to it | `installer/mpv-patches/libplacebo-0019-renderer-dovi-composed-hook-stage.patch` (the same, applied after 0018) | `29540cb28fe4d34d5e8f72e13caedb8aad0d5299e454c38f2cec668ad43222f0` |
| the next change to it | `installer/mpv-patches/libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch` (the same, applied after 0019) | `dee4cb5936e8cdb299a9af01e13c4ae915a12a688e6b5e03d94b2d99994f0adb` |
| the next change to it | `installer/mpv-patches/libplacebo-0021-renderer-frames-ahead-through-hooks.patch` (the same, applied after 0020) | `014bd688240804df0c9aefb6601ff590da44ee54422184ea3646f8326e78deb9` |
| the next change to it | `installer/mpv-patches/libplacebo-0022-custom-persist-keeps-frames-ahead.patch` (the same, applied after 0021) | `5711e0196137c44b805f992600193f9725c7aac916f76957090a4bb7e22d9439` |
| the next change to it | `installer/mpv-patches/libplacebo-0023-gpu-a-recording-gpu.patch` (the same, applied after 0022) | `30ef2885c7bf5bc736e5b08bfec3aca5b5c81027a08b66b69efbeeb54bd2672b` |
| the next change to it | `installer/mpv-patches/libplacebo-0024-renderer-next-frame-rendered-ahead.patch` (the same, applied after 0023) | `3785ac32f301062d3e10c7bf7464cd9618da60128ed5507e40ec8aab7b28582b` |
| the next change to it | `installer/mpv-patches/libplacebo-0025-dovi-offsets-and-trims.patch` (the same, applied after 0024) | `47a7dad4c321646415cc7dc76ae9c190475322159e299a40168ad730a5f7573a` |
| the next change to it | `installer/mpv-patches/libplacebo-0026-dovi-remaining-levels.patch` (the same, applied after 0025) | `11cc31d009068bd4ec8a54e1c13ce64ee9d74d46ca2085c77f3f6093a2c5ae63` |
| the next change to it | `installer/mpv-patches/libplacebo-0027-shaders-colorspace-trim-names-its-trims.patch` (the same, applied after 0026) | `5366cfe5b79e6bf37fbb4e15bcec313d4c6d6ad4d29d515bd2c25e07692c27a5` |
| the next change to it | `installer/mpv-patches/libplacebo-0028-shaders-colorspace-surround-correction.patch` (the same, applied after 0027) | `a8e2d19a55a9137946dade2ec3dcd4b980bc4fc62d1cdb5b35d820a4b78504c4` |
| the next change to it | `installer/mpv-patches/libplacebo-0029-shaders-colorspace-levels.patch` (the same, applied after 0028) | `af53c883f055ac06703ffd04db3d184d1734c17bd02b00ac9ed3d94dee36ee76` |
| the next change to it | `installer/mpv-patches/libplacebo-0030-renderer-keep-detected-peak.patch` (the same, applied after 0029) | `9b974b1ea5f6422dcf47589ce0a746040890ba8cde85b3e05b542487a2f4ee0d` |
| the next change to it | `installer/mpv-patches/libplacebo-0031-dispatch-fragment-coordinate-for-dithering.patch` (the same, applied after 0030) | `3a514eaeeea12caa049c22009015d81a01046ca51723f64330b0910cbe4a0f03` |
| FFmpeg 939c2c733b770fe68bfa955d05edf2834b0551f4 | `https://github.com/FFmpeg/FFmpeg/archive/939c2c733b770fe68bfa955d05edf2834b0551f4.tar.gz` | `10350d85a8e1719cbc3db5ad50c3fef2aaae7f85af70a23f3326ab333f2b5716` |
| the change to it | `installer/mpv-patches/ffmpeg-0001-h264-hwaccel-a-new-hardware-decoder-on-a-flush.patch` (in `Source/LuxAcris-source.zip`, applied with `git apply`) | `acf7e2d1b18d05c69e84a1f4fdb337d4e5955a4d999a78bb0ddf49998123db47` |
| the next change to it | `installer/mpv-patches/ffmpeg-0002-pgssubdec-palettes-with-the-video-s-matrix.patch` (the same, applied after 0001) | `b913cf8e6c43a950915efafc44f4c6f2b987d3f3564b3a047be450a0c7f2b134` |
| the next change to it | `installer/mpv-patches/ffmpeg-0003-d3d11va-submit-each-frame-s-decode-at-its-end.patch` (the same, applied after 0002) | `2fc15b9023f9223e7434664e416fc650decdfaba30acdbf7ed82727f71886ce5` |
| the next change to it | `installer/mpv-patches/ffmpeg-0004-amfenc-the-sizes-the-encoder-takes.patch` (the same, applied after 0003) | `5379f16aa97943748945aec21bfb2f3cb74e474f8e775757f4678417cfd9d070` |
| libbluray a24f4fad4d62893de647abc8671397747b2359dd (1.5.1) | `https://code.videolan.org/videolan/libbluray/-/archive/a24f4fad4d62893de647abc8671397747b2359dd/libbluray-a24f4fad4d62893de647abc8671397747b2359dd.tar.gz` | `f596c2ede4131fa4471bb292c28c327ea2115b1a3ea010d6ddfb75f0935600b7` |
| libudfread 139a2194525f2745b98a98e4d8fa627d07440176 (libbluray's submodule; the archive leaves it out) | `https://code.videolan.org/videolan/libudfread/-/archive/139a2194525f2745b98a98e4d8fa627d07440176/libudfread-139a2194525f2745b98a98e4d8fa627d07440176.tar.gz` | `aaccb7877139abe3c47a6bdb142dc3b1f1ab885a0e4b4e956e631d7a0445f960` |
| libdvdread 7.1.1 | `https://code.videolan.org/videolan/libdvdread/-/archive/7.1.1/libdvdread-7.1.1.tar.gz` | `01a690d1b442dfbbf66e5bbe58604ddc42d5aba4334b7c9680d9d4dbd116c74d` |
| every other DLL, and the code linked or compiled in | MSYS2's source package of each package and version `msys2-packages.txt` names (`https://repo.msys2.org/mingw/sources/<base>-<version>.src.tar.zst`, the base from pacman's database: libgcc and libstdc++ share GCC's), as `corresponding-source.txt` lists them; packages leave the mirror in time, so the runtime archive's copy is the one the offer relies on and the release publishes | each in `corresponding-source.txt` |

## Images and clips

No tracked picture shows a film, but the deck's: its slides show frames of one openly licensed film,
Tears of Steel (CC) Blender Foundation | mango.blender.org, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/),
cropped, scaled and processed as each slide says, with that credit on every slide that shows one. The
website shows the film panels of two of those slides, cut out unscaled, with the same credit under them.
`tests/test_shipped_images.py` fails when a tracked image, video or PDF is not one of these named
files and lies outside the folders whose pictures the project draws or renders from synthetic input:

| Folder | Made by |
|---|---|
| `docs/user-guide/` | `scripts/capture_user_guide.py`, from its synthetic clip (a drawn dusk sky over a dark band), off-screen |
| `site/player.jpg` and `site/picture.jpg` | Two silent clips made from OpenAI ImageGen stills. Off-screen captures with the `Capture` API in `scripts/capture_user_guide.py`, using a custom `run` for the website. Mountain (`--clip ridge.mkv --start 7`) with `show_controls()` and `frame(menu=False)`. Sunset (`--clip sunset.mkv --start 12`) with `menu.options('deband')` and `frame()`. Both PNGs exported to JPEG with FFmpeg (`-c:v mjpeg -pix_fmt yuvj444p -q:v 1`). |
| `site/post-processing.jpg` | `docs/user-guide/post-processing.png` saved as JPEG (quality 88, no chroma subsampling) |
| `site/upscale-*.jpg` and `site/deband-*.jpg` | The three film panels of `docs/deck/slides/double.png` and of `deband.png`, each 512 × 512 at (128, 198), (672, 198) and (1216, 198), cut out unscaled and saved as JPEG (quality 90, no chroma subsampling); Tears of Steel, credited under them on the page (`tests/test_site.py`) |
| `site/breakout-*` and `site/preview.jpg` | Unchanged marks from `docs/brand/` and a social preview made from the dark lockup, website text and the player screenshot, rendered at 1280 × 640 in headless Chrome. The download arrow in `site/index.html` was drawn for the site. |
| `docs/brand/png/`, `docs/brand/concepts.html` | `docs/brand/tools/build_brand.py`, offscreen Qt; the player mock-ups lie over a drawn frame (`docs/brand/mock-frame.png`, a dithered gradient) |
| `luxacris/assets/`, `edge-extension/icons/app-*.png` | the Breakout mark |
| `edge-extension/icons/` (others) | Material Design Icons through QtAwesome |
| `tests/data/golden/inputs/` | `scripts/golden_frames.py`, from synthetic scenes |
| `luxacris/calibration/` | `scripts/make_calibration.py` |
| `docs/deck/lux-acris.pdf`, `docs/deck/slides/double.png`, `deband.png` and `hdr.png` | the deck's own export to PDF, and three of its pages, each rendered and scaled, the film panels of the first two as the deck's own picture files, not scaled (the README's pictures, which the installed guide carries too): the only pictures of a film, the one named above |

A folder alone does not vouch for a picture: each one is listed with its SHA-256 in
`tests/data/pictures.json`, and a new or changed picture fails the test until it is listed
(`python tests/test_shipped_images.py --update`, run after its generator, once each new picture has been looked
at). Pictures embedded as `data:` URIs are read in pages, Markdown, SVG, CSS, JavaScript, JSON and Python.

Outputs that show other films (look frames, measurement captures) are kept outside the repository.

## Source offer

`Licenses/LuxAcris-SOURCE-OFFER.txt`, made by the build from `installer/source-offer.txt` with its
versions put in (`source_offer`), is the player's source offer under GPLv3 section 6 and, for the
PyInstaller bootloader, GPLv2 section 3. The notice points to it. It does two things:
1. **Source alongside.** It names the source the install folder holds: `Source/LuxAcris-source.zip`
   (the application and its build scripts: every file of the commit the build is made from, as
   committed; [INSTALLER.md: Build](../../INSTALLER.md#build)) and the changed mpv's, libplacebo's and FFmpeg's
   source tarballs and patches in `Source/`: `MPV_SOURCE` in `scripts/build_installer.py`, `{name in Source/: (path,
   SHA-256)}`, today GitHub's archives of mpv at e470f8986e, of libplacebo at c42968d8 and of FFmpeg at 939c2c733 (from
   the runtime archive) and the patches to each. The build copies them checked against their pins, and the offer says
   mpv.exe is changed and where the changed source is; its mpv paragraph names the Lux Acris build and `corresponding-source.txt`.
2. **A written offer** for the complete corresponding source of the GPL and LGPL parts: mpv.exe
   with the libraries linked into it and its build scripts, Qt 6.11.2 with PySide6 and shiboken6,
   the PyInstaller bootloader, and the player itself. It runs for at least three years after the
   version was last distributed, on a physical medium at cost or as a download at no charge, to
   anyone who has a copy.

The release's `LuxAcris-mpv-<build>.zip` ([release.md](release.md)) is the same mpv build as object code on its
own: it carries its own written offer, `SOURCE-OFFER.txt` (`installer/mpv-source-offer.txt` with the version and
the build put in, `scripts/build_release.py`), on the same terms, and `corresponding-source.txt`. Neither a
checkout (`scripts/bootstrap.py`) nor the players install the offer's file.

Its one address is the release page of its version (`https://github.com/luxacris/luxacris/releases/tag/v<version>`),
where the same source zip is published as `LuxAcris-Source-<version>.zip` ([release.md](release.md)), with the
other programs' corresponding source beside it (below); the offer holds without it. The distributor's fields are
filled in, in `installer/source-offer.txt`: requests go to the contact address NOTICE gives, and the offer names
its distributor. A field left as `[FILL IN: ...]` in a later edit makes the build warn and list it in
`build-info.json` as `source_offer_unfilled`.

**Beside the download.** Each release publishes the complete corresponding source of the installer and of the
mpv build in the same place as the files themselves, the release's page
([release.md](release.md#the-release-files)): `LuxAcris-Source-<version>.zip`, `LuxAcris-mpv-<build>-Source.zip`
(every file the mpv build's `corresponding-source.txt` names, with that file:
[above](#the-corresponding-source-of-mpv)) and `LuxAcris-Qt-PyInstaller-Source-<version>.zip` (the archives
`installer/offer-sources.json` names: [below](#the-corresponding-source-of-qt-pyside6-and-the-pyinstaller-bootloader)).
The installer's offer names the three; the mpv build's names `LuxAcris-Source-<version>.zip` and its own
source archive. So each release does both: its files have their corresponding source beside them, in the same
place (GPLv3 section 6(d)), and the installer and the mpv build carry the written offer (section 6(b)).

Making the offer holds whoever distributes the installer to it: they must be able to supply, for
three years after the last download of each version, the corresponding source of that version's
binaries. For mpv and its libraries the runtime archive keeps them per build (above, *The
corresponding source of mpv*). For Qt, PySide6 with shiboken6, and the PyInstaller bootloader: below.

### The corresponding source of Qt, PySide6 and the PyInstaller bootloader

Kept in the offer's store for each shipped version; each release publishes them and its `release.json` names
them (`offer_sources`). Each archive is exactly as its project publishes it, for the versions the build pins (Qt and
PySide6 6.11.2, PyInstaller 6.22.3), checked against the size and SHA-256 its origin publishes.
`installer/offer-sources.json` pins each file (URL, size, SHA-256) with the files of the bundle's `_internal` it
covers (`shipped`, as patterns), and names the files there under neither the GPL nor the LGPL (`not_offered`).
`scripts/build_release.py` stops a release when an archive is missing or differs, when the file is for other
versions than the build pins, or when the bundle holds a file under `_internal/PySide6` or `_internal/shiboken6`
that neither list matches ([release.md](release.md), step 2). The release uploads them as they are kept, in
`LuxAcris-Qt-PyInstaller-Source-<version>.zip` (the archives the file names, no other file of the store), and they
are what the written offer supplies. `tests/test_build_release.py` fails when the build's Qt, PySide6 or PyInstaller
version changes and the file does not, and checks the patterns against the frozen build's file list.

The Qt part is the Qt module source archives that cover the Qt DLLs and plugins the build freezes (a frozen build, `_internal/PySide6`), not the whole of Qt:

| Archive | Covers | From |
|---|---|---|
| `qtbase-everywhere-src-6.11.2.tar.xz` | `Qt6Core`, `Qt6Gui`, `Qt6Network`, `Qt6Widgets`; the generic, image format (gif, ico, jpeg), network information, platform, style and TLS plugins | download.qt.io, Qt 6.11.2 `submodules/` |
| `qtsvg-everywhere-src-6.11.2.tar.xz` | `Qt6Svg`; the SVG icon engine and image format plugins | the same |
| `qtimageformats-everywhere-src-6.11.2.tar.xz` | the icns, tga, tiff, wbmp and webp image format plugins | the same |
| `qttranslations-everywhere-src-6.11.2.tar.xz` | the translations (`qt_*.qm` with `qt_help_*.qm`, and `qtbase_*.qm`) | the same |
| `pyside-setup-everywhere-src-6.11.2.tar.xz` | PySide6 and shiboken6 (`pyside6.abi3.dll`, `shiboken6.abi3.dll` and their modules; PyPI has no source distribution of either) | download.qt.io, Qt for Python `PySide6-6.11.2-src/` |
| `pyinstaller-6.22.3.tar.gz` | the bootloader of `luxacris-core.exe` (the source distribution's `bootloader/`) | PyPI |

The Visual C++ runtime DLLs beside the Qt DLLs are neither GPL nor LGPL and need no source here (their terms:
[Shipped in the installer](#shipped-in-the-installer)). A Qt module or plugin that a later build freezes and none of these covers stops the release
until its archive is kept and named in the file.

## Gaps

What the build still does not carry, each needing a text found and pinned by hand, or a decision: none today.

## Open questions

For the maintainer, or a lawyer; none is decided here.
1. **Whether the Visual C++ runtime DLLs ship as they may.** Visual Studio 2022's licence terms let whoever builds a
   program with it distribute them as Distributable Code: here those who built the PySide6 and shiboken6 wheels.
   The release passes on the wheels' copies. Whether that right reaches the release, and whether the notice's
   entry, Microsoft's list of distributable files and the runtime's own terms (an end-user licence) are all those
   terms ask of it, is open: no lawyer has been asked, and the exposure is not known.
