# Compatibility

**Test machine:** Windows x64, AMD Radeon RX 9070 XT, a current AMD driver and Chrome.
**Last full check:** browsers 2026-09-29; GPU and Vulkan Video rows 2026-10-02 (AV1 2026-10-03).
No NVIDIA, Intel GPU or Mac was available.

This page separates runtime verification from code and documentation review. On Chrome, the native
host registration, live YouTube handoff, a picture setting change and keyboard pause were verified.

## Browsers

| Browser / OS | Current status | Evidence / remaining work |
| --- | --- | --- |
| Edge / Windows x64 | Live handoff, return and navigation verified | Native messaging, YouTube handoff, original controls, GPU settings, return position. Live in Edge 156 (2026-11-07, a throw-away profile, In the page, read from the player's and the page's state): checklist step 1 (a video paused at 30.9 s and 1.5×, set on the page's video, went to the player paused at its time and speed) and step 2's In the page half (a recommended video, and one chosen after a search, followed). The handoff took YouTube's volume and mute (5 %, muted), and switching back resumed the page at the player's time. Not checked there: step 2's detached half, steps 3–7, the overlay's picture, and sound (muted throughout). |
| Chrome / Windows x64 | Live handoff and controls verified | Same MV3 extension and stable ID; separate Chrome registry key. Launched the player, changed a picture setting, paused via keyboard and switched back. See ad return note below. |
| Safari / macOS | Not supported | Needs a Safari app extension, native handler and a macOS player port |
| Edge or Chrome / macOS | Not supported | Extension code is reusable, but Windows installer/launcher and native rendering must be ported |
| Firefox 140+ / Windows x64 | Live handoff and controls verified in a detached window; In the page verified on a test page | Windows Setup offers the Firefox connection. The release notes name the compatible signed add-on when available. Firefox 159 passed the visible browser checks below. Firefox 162.0 loaded the folder and XPI in a temporary profile, and placed In the page over a test page's player on a hidden desktop. In-page picture processing stays off. See [Firefox on Windows](#firefox-on-windows). |
| Mobile browsers | Not supported | This project starts a desktop Python/mpv process |

On YouTube the browser only sends control messages; mpv in the native app performs
decoding and rendering. On other sites the extension processes the picture in the
page with WebGPU, so the GPU and the browser version decide which stages run
([docs/dev/browser-processing.md](docs/dev/browser-processing.md)).
Edge, Chrome and Firefox can each control the same native player, but session ownership is
stored separately per browser. Each browser's sign-in is its own: the player uses the one that came with
the last video a browser handed to it, turning the sign-in off in one browser ends only that browser's (with
a player of the same version as the extension), and closing a tab takes back only that tab's own video.
Simultaneous control from more than one browser has not been validated; use one controlling browser at a time.

Signed-out Chrome exposed two advertisement-specific issues: an ad card could
cover the custom settings menu, and returning to YouTube could seek the ad
timeline to the content's saved position. The menu now sits above that card;
return waits for the ad to finish and for matching content metadata before
restoring position, speed and pause state. A regression test covers the delayed
metadata transition; in Chrome the menu shows above the ad card, and a return
during an ad break waits for the ads, then restores the position, paused.

### Chrome on Windows

```powershell
.\install-browser.ps1 -Browser chrome -DryRun
.\install-browser.ps1 -Browser chrome
```

Load the existing `edge-extension` folder through Chrome's **Load unpacked** UI,
refresh YouTube and enable the Lux Acris switch. The same folder serves Chrome;
the extension itself uses Chromium MV3 APIs, not an Edge-specific API.
The installer writes only this host's current-user registry entry and manifest.
It does not install Chrome, alter browser policy, or touch profiles.

For removal use `install-browser.ps1 -Browser chrome -Uninstall`.
Remove the browser extension separately.

### Firefox on Windows

Select **Enable the Firefox connection** in Windows Setup. Browser setup and the release notes give the
compatible signed add-on and its download instructions when available. Firefox 140 or later is required.
For a temporary add-on from a checkout, run the following commands.

```powershell
.\install-browser.ps1 -Browser firefox -DryRun
.\install-browser.ps1 -Browser firefox
```

The checkout script registers its own current-user Mozilla host manifest for `browser@luxacris.com`
and builds the extension in `build\firefox-extension`, with an XPI beside the folder.

In Firefox open `about:debugging`, choose **This Firefox**, then **Load Temporary Add-on…**,
and select `build\firefox-extension\manifest.json`. Refresh YouTube and enable the Lux Acris
switch. Firefox removes a temporary add-on when it closes, so load it again after a restart.
A permanent installation needs a package signed by Mozilla.

Differences from Edge and Chrome:

- **In the page takes the page's place from the page.** Firefox draws all its tabs in one window,
  so the page itself says where it is on the screen, and the picture keeps to Firefox's window as it
  moves; Edge and Chrome give each page a window of its own. While the window is resized the picture
  hides until the page reports its new place. With Firefox's fingerprinting protection on
  (`privacy.resistFingerprinting`) the page cannot say where it is: the switch plays the video in a
  **Detached window** at once and the page says why, and the gear and the popup show In the page
  greyed with the reason. A page first opened in Firefox's full screen cannot tell that the
  protection is on; there the picture finds no place over the page, and after 3 seconds the video
  moves to the detached window and the page says so.
- **Firefox draws some of its own interface inside its window, over the page.** The picture hides
  while Firefox's own interface has the focus, such as the address bar (whose suggestions Firefox
  draws over the page), the find bar or the sidebar; click the page to bring it back. The link
  address Firefox shows at the bottom while a link is pointed at, and its notice that a page is in
  full screen (for its first few seconds; Esc leaves full screen as usual), sit under the picture
  where it covers them. Firefox's menus open in windows of their own above its window, which the
  picture stays below.
- **Firefox's forks** (LibreWolf, Waterfox, Floorp, Zen and others): the player follows the window of
  Firefox itself only. Where the add-on runs in a fork, videos play in a **Detached window** and the
  page says why; so do Chromium's forks (Brave, Vivaldi and others) with the extension.
- **A desktop player from before In the page came to Firefox**: the add-on does not ask In the page
  of it; videos play in a **Detached window** and the page says to update the player.
- **Picture processing on other sites stays off.** Firefox does not report the colours of a
  video's frames: for SDR, HDR (PQ, HLG) and BT.2020 clips alike, its `VideoFrame.colorSpace`
  is empty. An HDR video could not be told from SDR, so the popup's switch is disabled and
  says why. Firefox 159 also cannot show a 16-bit canvas; the extension would fall back to the
  browser's 8-bit format ([docs/dev/browser-processing.md](docs/dev/browser-processing.md)).

What was verified in Firefox 162.0 (2026-12-09, automated, the tests' own copy of Firefox in a
throw-away profile on a hidden desktop, at one display scaling):

- the popup offered In the page as the default, and Detached window;
- a real player's picture sat over a test page's player, as Firefox's own picture of the page showed
  it: it followed the window moved in steps by the test (the page saying nothing), kept to the window
  past a report the page read before a move (the page read its place again), hid while the window was
  resized until the page reported its new place, and followed the page as it scrolled and zoomed
  (150 %), the player's full screen and back; it hid while another tab was in front;
- with Firefox's fingerprinting protection on, a page first read windowed said it could not give its
  place, then also in the player's full screen and in Firefox's own full screen (F11); a page first
  read in full screen could not tell; without the protection, a page gave its place;
- a fork's stand-in (the tests' Firefox under another program name) reached the native host, which
  said In the page cannot run there; Firefox itself was told it can;
- the reason a native connection closed came on the port;
- the app menu and the page's context menu opened in windows owned by Firefox's window, and the
  full-screen notice was drawn inside it; with the address bar focused, the page reported that it
  had lost the focus.

Not verified there: YouTube itself In the page in Firefox (the picture's binding to the window that has
the focus cannot run on a hidden desktop, which has none), a real fork, a visible Firefox, other display
scaling, a second monitor, a drag by the mouse (Windows' own move loop), and the menus seen over the
picture (read from their windows only).

What was verified in Firefox 159.0.1 (2026-11-05, automated, in a throw-away profile), before In the page
came to Firefox:

- the folder and the `.xpi` installed as temporary add-ons;
- the popup offered only Detached window and said why;
- the add-on reached the native host through the registry key and was answered;
- In the page was refused with its reason;
- processing stayed off on SDR and PQ videos.

Live in a visible Firefox 159.0.1 on YouTube, signed out (2026-11-05, the
[browser checklist](docs/dev/testing.md#browser-acceptance-check), driven with WebDriver BiDi's
trusted input):

- a paused video went to the detached window at its time and speed (20.1 s, 1.5×), and a
  playing one kept playing;
- YouTube's play/pause, seek bar, J and L, volume, speed and quality (1080p) drove the player.
  Sharpening High, Rescale off and B twice came back as chosen;
- a recommended video followed into the detached window. So did one chosen after Home and a
  search;
- F, the full-screen button and Escape took the detached window in and out of full screen, and
  Firefox's own page stayed as it was;
- Enter worked the switch, and Enter, the arrows and Escape worked the gear. Letters typed into
  YouTube's search went into the box (signed out, the page had no comment box to type in);
- switching back restored the position, speed and play state, with the page's sound on;
- closing the detached window turned the switch off with a note, and the next switch started a
  new player.

Not verified there:

- Browser playback that resumes past what YouTube had already loaded. YouTube loads nothing new
  in a Firefox under WebDriver, with or without the extension, and its page then says "Something
  went wrong".
- Space on the switch. WebDriver's Space presses no button in Firefox, not even a plain one.
- YouTube's captions (step 3), and switching back while YouTube's player shows something other
  than the video (step 5): not tried in that run.
- Step 6: In the page was not available in Firefox then.

For removal use `install-browser.ps1 -Browser firefox -Uninstall`, and remove the add-on in
`about:debugging` (a temporary add-on goes when Firefox closes).

### Why Safari needs a port

Safari native messaging targets a native Safari app extension inside a containing
macOS app; a Chromium Windows registry entry and a Windows native-host executable cannot
provide that receiver. Lux Acris has no Xcode app/extension, signing, native handler,
and distribution packaging. Conversion of the JavaScript/manifest alone is insufficient.
The persistent Chromium native port and Windows launch assumptions also need testing
against Safari's messaging lifecycle and containing-app restrictions.

The native player launches a separate mpv process and embeds it with `--wid`.
The current mpv manual documents this embedding for Windows, X11 and Android;
this is not a validated macOS embedding strategy. A proper Mac version needs an
in-process libmpv rendering integration or a separately managed mpv window, plus
Mac setup/launch scripts and Retina/fullscreen/overlay testing. No Mac build is claimed.

## GPUs

| GPU / OS | Current status | Rendering / decoding route |
| --- | --- | --- |
| AMD RX 9070 XT / Windows | Tested | Vulkan (default), Direct3D 11 and OpenGL rendering; Vulkan Video on Vulkan (D3D11VA-copy or software for what it cannot decode), D3D11VA on Direct3D 11 |
| NVIDIA / Windows | Expected on supported drivers; hardware test pending | Vendor-neutral Vulkan path (Direct3D 11 if Vulkan cannot start); mpv also supplies NVDEC for compatible rendering contexts |
| Intel integrated / Arc / Windows | Expected on supported drivers; hardware test pending | Vendor-neutral Vulkan path (Direct3D 11 if Vulkan cannot start); actual codec and bit-depth support depends on GPU generation |
| Apple Silicon / macOS | mpv has a platform route; this application is not ported | VideoToolbox decode with an appropriate macOS GPU output/build |
| Intel / AMD Mac | This application is not ported | Driver, OS, codec and mpv-build dependent; do not infer support from Windows results |

Defaults are `gpu-next`, Vulkan (`--gpu-context=winvk,d3d11`: Direct3D 11 only
if Vulkan cannot start, and the player then names Direct3D 11 and the reason in
its I overlay / video information and Playback log), and `hwdec=vulkan,auto-safe`
(Vulkan Video, else mpv's safe pick; `auto-safe` on the other APIs).
Shaders and the built-in scalers contain no CUDA, RTX, or vendor-specific code.
This does not guarantee identical driver behavior, HDR output, or 4K/60 performance.
No RTX Video Super Resolution or Intel vendor enhancement is integrated; Double, the
player's own learned doubler, runs as a portable shader.

Real local driver tests passed for D3D11, Vulkan and OpenGL with CPU-decoded
gradient video, debanding, the sharpening shader, and Bilinear/Spline36/Lanczos scaling.
These tests validate GPU processing independently of hardware decoding. They do
not emulate NVIDIA or Intel, benchmark throughput, or verify every codec/profile.
The separate online test verifies the selected decoder, quality reload and captions.

### Vulkan Video by vendor

The player asks mpv for `hwdec=vulkan,auto-safe` on Vulkan. mpv's `auto-safe`
never picks Vulkan Video itself (it is not on mpv's safe list), so it has to be
named first. Whatever decodes is named in the local player's I overlay, the
stats of the YouTube player and the extension's Post-processing menu. When
Vulkan Video cannot decode a video, they add the reason. For a codec Vulkan
Video supports, it reads, for example, `decoder software · Vulkan Video cannot
decode hevc yuv422p10 on this GPU`. For a codec it has no decoder for at all
(MPEG-2, VC-1, MPEG-4 ASP), it reads `Vulkan Video has no mpeg2video decoder`.
Cover art and other still pictures get no such note. The bundled FFmpeg
(N-126918, after 8.0) has Vulkan decoders for H.264, HEVC, AV1 and VP9.

AV1 never goes to Vulkan Video, on any GPU: on the RX 9070 XT it decodes AV1 with
more than one tile wrong (a green picture; at most the start of the first tile is
right), and YouTube's AV1 is
always tiled. The next decoder in the list (D3D11VA-copy here) decodes it, and
the line reads `Vulkan Video is off for AV1: it decodes tiled AV1 wrong (a green
picture)` (design 11.10 in docs/local-player-design.md).

Only the RX 9070 XT row is tested here. The other rows are research from vendor
release notes and mpv/FFmpeg issues and are untested.

| GPU / driver | H.264 | HEVC 8/10-bit | VP9 | AV1 | Status |
| --- | --- | --- | --- | --- | --- |
| AMD RX 9070 XT (RDNA 4), Windows | yes; 4:2:2 no (software) | yes; 4:2:2 and 4:4:4 no (software) | yes (8 and 10-bit) | tiled AV1 comes out green (single-tile is right), so AV1 is kept off (D3D11VA-copy) | Tested. MPEG-2 (no Vulkan decoder on any GPU): software |
| AMD, other | yes | yes | driver 25.10.2 or newer | RX 6600 or newer | Research |
| NVIDIA Ampere or newer | yes | yes | driver R580 or newer | yes | Research |
| NVIDIA Pascal / Turing | yes | yes | R580 or newer | no | Research |
| Intel | yes | yes | no Vulkan VP9 | driver 101.6632 or newer | Research. mpv's FAQ calls Intel on Windows unclear and untested |

Also tested on the RX 9070 XT:

- **Interlaced H.264.** mpv's automatic deinterlacing wants `bwdif_vulkan` for
  Vulkan Video's frames, and the bundled FFmpeg lacks it. mpv says "creating
  deinterlacer failed" and shows the fields combed. The player then switches
  that video to `vulkan-copy`, so mpv deinterlaces on the CPU. The
  Deinterlacing row reads `Auto · active (CPU)` and the renderer line gives the
  reason. If deinterlacing still fails, the row reads `Auto · failed`. The next
  video starts on Vulkan Video again.
- **H.264 coded size.** Vulkan Video hands the shaders H.264 frames at their
  coded size (1920×1088 for 1080p). Restore and Deband process just the
  picture. If one of them does not run, it is switched off and the player says
  so.

Known NVIDIA issues on Windows (research, untested here):

- The window turns transparent when the NVIDIA overlay's notification appears
  (mpv issue 18206, open, seen with driver 610.62). Workarounds: turn off the
  NVIDIA overlay, or set `LUXACRIS_GPU_API=d3d11`.
- Creating the Vulkan device takes about 2 s (mpv issue 13019), which delays
  the first frame.

### Test pack (another PC)

One command checks a PC and zips the results to send back. It needs no Python on an installed
build:

```powershell
& "$env:LOCALAPPDATA\Programs\Lux Acris\luxacris-core.exe" --test-pack
# from a checkout:
.\.venv\Scripts\python.exe -m luxacris.test_pack
```

It writes `Documents\Player test pack <date> <time>.zip` (or the path given after `--test-pack`),
prints each step, and takes about 4 minutes on the RX 9070 XT (234 s, a 0.4 MB zip). Nothing is installed or changed, nothing
appears on screen, takes focus or makes a sound: every run renders into a window that is never shown,
without audio output. It runs at below-normal priority.

1. **Diagnostics:** Windows, the graphics adapters and drivers, every display (mode, refresh
   rate, HDR, luminance), mpv, Vulkan, and the player's playback check (the GPU interface and
   decoder the player would use, dropped frames, GPU pass times).
2. **Decoding:** two seconds of 1080p24 H.264, HEVC 10-bit, VP9 and tiled AV1 (made on the spot by
   the bundled mpv), each on Vulkan (Vulkan Video, D3D11VA-copy, software), Direct3D 11 (D3D11VA,
   software) and OpenGL (mpv's safe pick, software). Each run reports the decoder mpv really used,
   dropped frames, the GPU time per frame, and whether its last frame matches software decoding on
   the same API. A mismatch (such as Vulkan Video's green AV1 tiles) is listed as DIFFERS and its
   frame kept.
3. **Processing:** the player's plugins on 1080p H.264, on Vulkan and Direct3D 11: Restore,
   Deband, Double, Sharpen and Dither up to a 3840×2160 window, then Restore, Deband, Downscale,
   Sharpen and Dither down to 1280×720, with each plugin's GPU time, the dropped frames and the
   time to the first frame. The shaders compile cold (no shader cache), so that time includes
   compiling them: 6.1 s and 3.6 s on Vulkan, 83.8 s and 31.2 s on Direct3D 11 on the RX 9070 XT.
   The plain (non-matrix-core) shader variants run here.

The zip holds `summary.txt` (read this first), `results.json`, `diagnostics.txt`, the mpv logs
(without libplacebo's shader listings) and the mismatching frames. It contains no file or folder
names and no user name. `--quick` is a smoke test: H.264 decoded on Direct3D 11, the 720p processing
run on Vulkan, no playback check.

The real-GPU test suite is still the deeper check where a checkout is available:
`python scripts/test_tiers.py --integration` ([docs/dev/testing.md](docs/dev/testing.md)), and
`LUXACRIS_GPU_MATRIX=1` for Direct3D 11, Vulkan and OpenGL through the player. Repeat on actual
NVIDIA/Intel hardware for SDR/HDR on screen, full screen, subtitles, seeking and sustained 4K/60
playback, which the pack does not cover.

### Driver troubleshooting

These optional variables affect the next player launch, not a currently running player:

```powershell
$env:LUXACRIS_GPU_API = 'd3d11'  # vulkan, d3d11, opengl, auto (mpv's pick); unset: Vulkan, D3D11 fallback
$env:LUXACRIS_HWDEC = 'no'      # CPU decode; GPU rendering/post-processing stay enabled
.\run.ps1
```

`LUXACRIS_HWDEC=auto-copy-safe` is another fallback if direct decoder/render interop
fails. It can cost memory bandwidth. Explicit decoder selections are available
for diagnosis; mpv's manual lists renderer/API restrictions (for example D3D11VA
requires a suitable D3D11 context). Do not force NVDEC simply because it appears
in an AMD/Intel machine's compiled decoder list. Vulkan Video is zero-copy on
Vulkan; mpv gives the shaders its H.264 frames at their coded size (1920×1088
for 1080p), which Restore and Deband accept (up to 63 rows or columns of
padding), and a shader that still does not run is switched off with the reason
shown. `LUXACRIS_HWDEC=auto-safe` on Vulkan decodes with `d3d11va-copy`, whose copy
back drops frames with 4K HEVC at 120 fps on the tested RX 9070 XT. Unset the variables to
restore defaults.

## Primary references

- [Chrome native messaging: manifests, registry and OS-specific host locations](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging)
- [Apple: messaging between Safari extensions and their native app](https://developer.apple.com/documentation/safariservices/messaging-between-the-app-and-javascript-in-a-safari-web-extension)
- [Apple: assess Safari extension compatibility](https://developer.apple.com/documentation/safariservices/assessing-your-safari-web-extension-s-browser-compatibility)
- [mpv manual: GPU backends, hardware decoding and window embedding](https://mpv.io/manual/stable/)

