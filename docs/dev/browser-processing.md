# Picture processing in the browser

Lux Acris for the browser (the extension in `edge-extension/`) can also process the picture of
videos on other sites, in the page, with WebGPU. This page is the current state: what runs,
how it decides, where the code is. What the user sees is in the
[user guide](../user-guide.md#picture-processing-on-other-sites).

YouTube itself never goes this way: it plays in the YouTube player (`LuxAcris-Browser.exe`) with the full picture
chain. Its own fullscreen window can match the display to the video. In the page it keeps the desktop rate
because the browser is under the picture. Sync in the Motion menu times playback to that rate. See [Refresh rate](../user-guide.md#refresh-rate). A site with DRM cannot be processed at all.

## Turning it on

The popup shows a **Picture processing** switch for one site of the current tab: the page's own,
or that of a frame in it, such as a video host's embedded player ("The popup's site", below).
Turning it on asks for that site's host permission (an `optional_host_permissions` grant, asked
inside the click).
`processing/sites.js` keeps the per-site settings in `chrome.storage.local` `sites`
(`{origin: settings}`) and registers one content script (`luxacris-processing`: `logic.js`,
`chain.js`, `content.js`) for every site that is on and still granted
(`permissions.contains` per site, so access to all sites given in the browser counts too); a
permission the user removes in the browser turns its site off, and turning a site off in the
popup gives its permission back (`LuxAcrisSites.release`, `permissions.remove`). A site that is
off, either way, is removed from `sites` with its settings (`LuxAcrisSites.remove`, `sync`): the
list holds only the sites that are on, and no record of the others (PRIVACY.md). A permission is
per host (`scheme://host/*`), so it stays while another site of the same host on another port
is still on. Only the service worker turns a site on or off, registers the content script and
starts it: it re-syncs on install, start-up and permission changes, and starts the script in the
open tabs of a site just allowed. The browser may close the popup while it asks for a site's access,
so the grant's work is the worker's. Right after the click's request the popup sends `processing-on`
(`{site, tabId}`), which the worker keeps in `storage.session` (`asked`) until the browser's answer:
its grant (at once where the access is held already, else on `permissions.onAdded`) saves the site on,
syncs and starts the tab the click was made in, whether the popup outlived the prompt or not. The
popup's own "no" (a refusal or a failed request, where the popup hears it) sends `processing-off`, the
next popup's open sends `processing-open`, and another click replaces it: each drops it, and the end of
the browser's session clears it. Left: a refusal the popup did not see, then that site granted in the
browser's own menu with no popup opened between, turns the site on and starts the click's tab.
`processing-off` (the switch turned off) forgets the site, gives its access back and syncs. These steps
and the syncs change the sites and the registration one at a time
(`inTurn`); a sync that finds the script registered (or gone) by another context updates (or
registers) it instead. Tabs are started after the step, outside it. Starting a tab puts the script
only into its documents whose site is on and allowed and that do not run it yet (an injected function
first returns each reachable document's `location.origin`, or nothing where the script runs; then
`documentIds`): never into the page around a frame that was turned on, which the popup's click lets
the extension reach (`activeTab`). Two starts at once can inject twice; the script's own guard keeps
one copy.

Processing runs only on a site that is on. While it is open, the popup reads once a second, in the
tab's documents it can reach (the page, through the toolbar click's `activeTab`, and the frames of a
site whose access is held), their sites, their processing reports and their frames' sites and sizes;
nothing of it is kept or sent (PRIVACY.md).

### The popup's site

The popup shows one view: a site, its settings and a note (`view` in `popup.js`), shown together.
The switch, the rows, the access asked for and the status line read it; a click, a row's change and
the browser's answer act on the view they were made in (an answer that comes after the person moved to
another site is not shown there). The settings are storage's and follow its changes
(`storage.onChanged`). The poll's function returns, for each document it reaches, its site
(`location.origin`: the URL's origin, the key of the content script's settings, the registration and
the start), its processing report where the content script runs, and its frames' sites (the origin of
each `src`) and sizes. The list holds the page's own site, the sites of other sites' frames of at least
320×180 in all those documents (the largest frame first), those of the documents it reaches, and the
site in view; never YouTube's, nor a document's of no site (`about:blank`). Until the person picks a
site in the list or uses the switch or a row, the view follows the video chosen below,
or the page's own site when there is no video. A manual choice keeps its site. A frame is never chosen
for the person nor said to hold the video: the popup sees a frame's video only once its site is on, and
does not see the frames inside a frame whose site is off. With more than one site the host line is the
list (`<host> · this page`, `<host> · embedded`), with the note `A video in a frame from another site
follows that site's switch and settings: choose the site in the list.` A site that is on with no
document of it running processing reads `Reload the page to start.`; a frame's site that the poll still
finds adds `A frame that has moved on to another site follows that site.` (a frame is listed by its
`src`, and one that has moved on is listed under its first site, whose access does not reach it), and
one it no longer finds reads `No frame of this site is on this page now.`

**Compare original** acts on the video shown in the popup. Within the selected site, or across
sites for the initial view, a video in Compare comes first, then one with a visible processed
picture, then a video whose status explains why processing is off. Within each group the
largest source picture comes first, with frame ID breaking ties. The popup starts Compare in
the displayed document. Turning it off or choosing a picture setting ends Compare in all
reachable documents of the selected origin in this tab. These actions run in the isolated world.

Bare B needs an eligible video in view. Focus on the document body or video qualifies. For
other elements the focused box must have area and fit entirely within the video's displayed
rectangle. A focused ancestor uses its content box, so the player's border and padding can
frame the video. A control below the video or a larger page container keeps B.
Text-taking inputs, textareas, selects, editable content, text roles and closed shadow
hosts keep B, as do modified keys and composition. The player consumes the press, repeats and
release together. The cue names the selected view while the chain rebuilds. When the video or
all chosen stages are off, the cue uses the same reason as the popup.

A plugin's script is injected only when a video in that frame needs it: the content script
sends `processing-stage`, and the service worker injects `processing/<plugin>.js` into that tab
and document only (`documentIds: [sender.documentId]`, Chrome and Edge 106 or later), only for
a message from the extension itself and a frame whose site is on and granted. A script that cannot be injected leaves its row at "Off ·
could not be loaded; reload the page to try again".

Whenever a site is turned on, `LuxAcrisSites.enable` checks its saved switch. If the site was off,
it starts with Restore, Deband and Sharpen on Auto, and Rescale on; Noise reduction starts off, as in the
players. A site already on keeps its settings. A record containing only `{on: true}` keeps all stages off.
Turning the site off forgets it.

The popup shows the stored mode. The page cannot read the codec or bitrate, so for Restore it assumes
a video is the usual web stream of the largest usual size whose frame (long side, short side) it holds
(`rca.auto.USUAL_STREAMS`, the streams the players' tiers are anchored on), and answers as the players'
`rca.auto.choose` answers that stream. That is an assumption about the video's rate, not a reading:
Restore uses the typical stream preset (`rca.auto.TYPICAL_STREAM_PRESET`) unless the video holds a
2560×1440 frame (1440p, 4K), where it is off, "Auto · off · web video of this size is usually a high
quality source"; sizes between the usual ones (2560×1080, 1920×1200) count as the usual stream below
them. Deband treats the video as a stream with unknown bitrate, and Sharpen uses its SDR stream
choice. In `processing/logic.js`, `preset` gives the preset a stage runs at on a video of a given size
(the site's choice, or Auto's answer by `AUTO_OFF`) when the page builds or times a chain. The page's
report gives Auto's pick for the playing video (`auto`), and the popup's Auto choice reads it in the
players' words ("Auto · off" where Auto leaves the stage off), the fixed label while no video is
reported. A change of the stored choice starts processing again only when what the playing video runs
changes: Auto and its matching manual choice share the GPU timing and the chain. The routine test in
`tests/test_browser_shaders.py` compares the `STREAM_AUTO` presets and labels with those rules and
the players' own row formatters, including Deband at 1080p and 1440p, and `AUTO_OFF` with the smallest
usual stream the players leave off.

Settings per site (`processing/logic.js` `settings`, clamped there):

| Row | Choices |
|---|---|
| Noise reduction | Off, `Denoise · keeps grain`, `Denoise · removes grain` (the players' levels, `config.DENOISERS`) |
| Artifact removal | `Auto · Restore detail`, Off, `Restore · compressed video`, `Restore · detail-preserving` |
| Debanding | `Auto · Deband compressed`, Off, `Deband · compressed video`, `Deband · detail-preserving` |
| Rescale | On, Off |
| Sharpening | `Auto · Medium`, Off, `Low`, `Medium`, `High` |
| Brightness, Contrast, Saturation | −20..20, 50..150 %, 0..200 % |
| Expand limited range | off / on |

## What never gets drawn over

The content script (`processing/content.js`) picks the page's main video: the largest
`<video>` whose area is at least 64×36 CSS pixels (2304; the sides are not checked one by one).
Once metadata is loaded, an element with no video picture is excluded.

A paused or playing video can report ready before its first frame is readable. Its rows then show
“Waiting for the video…” until the browser presents a frame and the session can check it again. Cross-origin
iframes get their own copy of the script (`allFrames`), which reads its own site's settings
(`location.origin`); the popup selects its initial site as described in "The popup's site".
A page back from the back/forward cache reads its site's settings and the gates again before it draws
(the changes made while it was away never reached it). Before any canvas exists it
checks, in this order, and stays off with the reason in the popup:

| Case | Detected by | Popup |
|---|---|---|
| Protected video | `video.mediaKeys`, or the frame read failing with `InvalidStateError` / `OperationError` | Off · protected video |
| Cross-origin video without CORS | `new VideoFrame(video)` or `importExternalTexture` throwing `SecurityError` | Off · this site's video cannot be read |
| HDR | `VideoFrame.colorSpace.transfer` is PQ or HLG | Off · HDR video is not processed in the browser |
| Colours not reported | `VideoFrame.colorSpace` has none of its four fields (Firefox). Chromium reports `fullRange` for decoded video, and names only six transfers (HDR's among them): a null transfer there is an SDR one such as bt470bg, and is processed | Off · the browser does not say whether this video is HDR |
| No WebGPU | no `navigator.gpu`, no adapter or no device | Off · no WebGPU |
| No canvas format | a WebGPU canvas takes neither `rgba16float` nor the browser's preferred format | Off · this browser cannot show the processed picture |
| Non-square pixels | the frame's display size differs from its coded visible size | Off · this video's pixels are not square |
| The video element itself in full screen | `document.fullscreenElement === video` (nothing can be drawn over it) | Off · the site shows the video alone in full screen |
| GPU device lost | `device.lost` | Off · the GPU stopped; reload the page to try again |
| An error the GPU reports while drawing | the device's `uncapturederror` event | Off · not enough GPU memory, or Off · the GPU could not run it |

While the video plays these are checked at each frame and the canvas is hidden, with the reason
in the popup, as long as they hold:

| Case | Detected by | Popup |
|---|---|---|
| The browser's own controls | `video.controls` | Off · the browser's own video controls would be covered |
| The browser's own subtitles | a text track with `mode === 'showing'` | Off · the browser's subtitles would be covered |
| A turned, mirrored or skewed video | a transform of the video or a container that turns, skews or reflects the picture | Off · the site turns, skews or mirrors the video |
| The video sits at its own depth in a 3D container | the video's depth differs from its sibling canvas | Off · the site moves the video in depth |
| Picture-in-picture | `document.pictureInPictureElement === video` | Off · the video plays in picture-in-picture |

A shared transform may move the picture in depth while keeping its plane upright. Positive
axis scales, zoom and these shared depth moves preserve coverage. A video that becomes protected after it started is hidden at its next frame. With no
stage chosen nothing is drawn either.

Each stage is made inside WebGPU error scopes (out of memory, then validation): a stage that
fails to be made or timed is off with its reason (Off · not enough GPU memory, Off · the GPU
could not run it) and the others still run. That holds for the chain that runs too: when it
cannot be made, the stage that failed (or the last one) gets a failure stored like a failed
timing and the chain is made again without it. A lost device keeps its own reason. Each draw
has its own error scopes, so an error a draw makes while a build's scopes are open is the
draw's: it stops drawing like an uncaught error and is never stored against a stage. When the extension is disabled, removed or
reloaded the page's copy notices (`chrome.runtime.id` gone) at its next frame or within 1 s,
and removes its canvas and listeners.

## The overlay

A `<canvas class="luxacris-processing">` is inserted right after the video, with
`pointer-events: none`, the video's `z-index`, and the position and size of the part of the
picture that is visible: `logic.fit` follows `object-fit` and `object-position`, so letterbox
bars and cropping stay the site's own. It is snapped to device pixels and re-placed on scroll,
resize, full-screen changes, every frame, a change of the video's or its parent's box
(`ResizeObserver`) and the 1 s scan, so a paused video's canvas follows the layout too. A site
that puts a container in full screen keeps the canvas, since it sits next to the video inside
it.

Compare belongs to the document. Its next video inherits the view, including when the page
replaces the video element. Shared site settings apply to every tab, while a popup picture
choice ends Compare in its own tab. Leaving the page ends its comparison. Turning the site
off clears Compare in all its documents. Turning Compare on hides the canvas at once.
Frame and layout checks continue, but the session skips the GPU draw. Turning it off draws
the current frame with the measured chain, including while paused. The report lists the
stages reaching the visible canvas. While comparing, an otherwise active stage reports
`Held while Compare original is on`. A stage or video already off keeps its reason.

A new source, coded frame size or site setting hides the canvas until its chain is ready.
A layout change keeps the running chain drawing while its replacement is measured and prepared.
When the new layout leaves the active scaler’s supported range, it keeps its last supported
raster and samples it smoothly at the new size until the replacement takes over. The original video shows when there is no drawable chain.

Frames come from `requestVideoFrameCallback`; pause, seek and resize draw through
`requestAnimationFrame`. Each draw imports the current frame (`importExternalTexture`, no copy
by the page), encodes the chain and submits it. The canvas is `rgba16float` with
`alphaMode: 'opaque'` where the browser takes it, else the browser's preferred 8-bit format
(`navigator.gpu.getPreferredCanvasFormat()`; Firefox 159 takes only that, `bgra8unorm`); the
format is tried once per device on a scratch canvas (`canvasFormat` in `content.js`), the chain is
built for it, and the report names it (`canvas`).

## The chain (`processing/chain.js`)

With a plane stage chosen:

1. **Unpack**: the browser's RGB picture to the planes the player's shaders work on: Y at full
   size and Cb/Cr at half size (a 2×2 mean), in code units (8-bit limited range codes, scaled by
   2^(bits − 8) for deeper video), with the matrix and range the frame reports
   (`logic.colours`).
2. **Plane stages**, in the player's order (`config.PIPELINE`): Denoise, Restore, Deband, Double. Each reads
   the planes the stage before it wrote; Restore luma only (the gate's step, below) writes the luma alone, and
   the stage after it and Pack read the chroma it read (`lumaOnly`).
3. **Pack**: the planes' change in RGB (final minus unpacked, chroma upsampled bilinearly) at each
   pixel of the chain's picture; after Double the change of the doubled luma against the same
   enlargement of the unpacked luma, on a grid of twice the size. The browser's own picture has one
   reading for every step: the frame sampled bilinearly where it is shown, its chroma upsampling and
   conversion the browser's. Present adds the change to it there, so a stage that changes nothing
   leaves the picture as the browser shows it at any size and crop.
4. **Rescale** enlarges or shrinks, to the size of the whole fitted video in device pixels, a picture
   the chain makes first: the browser's picture at each pixel of the chain's grid, read as above, plus
   the change. Cropping to the visible part follows scaling.
5. **Present**: the visible crop uses whole texels when the scaler raster matches the fitted device grid. Other frames use bilinear sampling. This pass
   applies the levels (brightness, contrast, saturation, range expansion) in Y′CbCr. Brightness, Contrast and
   Saturation are the players' too ([local-player-menus.md](../local-player-menus.md), Post-processing, Brightness
   and colour; `luxacris.levels`): Y′ = (Y′ − ½) × contrast + ½ + brightness, Cb and Cr times saturation. The
   players run them as one shader on the picture as shown (after scaling and tone mapping, before Sharpen), HDR
   video included, in the video's own colours on every output: SDR video in its own primaries and colour matrix,
   relative to the SDR white; HDR video in BT.2020, relative to 203 nits. Measured 2026-12-06 on the RX 9070 XT
   (Chrome; the players' shader in our mpv on Vulkan and Direct3D 11; every shot taken twice, repeats differ by 0),
   on the same frame at 1:1, a later run can fall a little outside. Where the frame's colours lie inside the RGB
   range, the page and the players on an SDR output give the same picture within 2 codes of 255 (1 at most
   settings; their unchanged frames differ by 1), each within the rounding of its frame of the definition (the
   players 2); on a PQ output the players' picture, taken back to BT.709 relative to the SDR white (203 nits), is
   within 1.5 codes of their SDR output's (Direct3D 11: 2.2, its unchanged frames 1.5 apart) and 2.1 of the page's;
   saturated colours below 8 codes, where gamma 2.4 is steep, differ up to 5 (Direct3D 11: 8, as much as its
   unchanged frames there). The browser hands the page its colours already cut off at 0 and 1, while the players
   keep what lies below black, above white or beyond the most saturated: on a test pattern of saturated colours
   the two differed there by up to 40 codes (Contrast 60 %). HDR video: on a PQ output within 1.3 10-bit PQ codes
   of the definition (Direct3D 11: 2.3), tone-mapped to an SDR output within 1 code in 16-bit shots (Direct3D 11:
   3); an 8-bit shot rounds the frame first, which near black is several codes. Its cost, from mpv's own pass
   timings while playing: on an SDR output in SDR video's own colours, where it applies directly to the signal,
   0.035-0.040 ms at 1080p and 0.12 ms at 2160p (the transforming form gives that picture within a quarter of a
   code at about twice the cost); with the transform 0.075-0.087 ms and 0.28-0.33 ms. Where no other pass already
   makes libplacebo draw the picture into an intermediate first (Sharpen does), the frame's passes take 0.10-0.15 ms
   and 0.34-0.39 ms in all with the direct form.
6. **Output stages** (Sharpen), where the player's run, at OUTPUT: on the picture as shown, after the
   levels and the scaling, at the canvas's size in device pixels. The present pass then draws into
   a 16-bit float picture of that size instead of the canvas, Sharpen reads it and writes a second
   one (`stage.encode(pass, input, output, width, height)`; the two are made again when the size
   changes), and a last pass copies the result to the canvas, clamped to 0..1. The values are the
   picture's signal as the canvas gets it (SDR, as the player's for an SDR output).

With no plane stage or scaler running, the present pass samples the imported frame directly. Timestamps,
when the gate times the chain, are written by its first pass and its last.

## The plugins' WGSL

Each plugin's browser script is generated from the player's own generator, found through
`luxacris.plugin_shaders.REGISTRY`, by a module that carries the plugin's licence:

| Script | Generator | Licence | What runs |
|---|---|---|---|
| `processing/denoise.js` | `luxacris/web_denoise.py` | GPL-3.0-only | Denoise, both levels without Temporal, 8/10/12-bit; from 16×16 (else Off · picture too small) |
| `processing/deband.js` | `luxacris/web_deband.py` | GPL-3.0-only | Deband, both presets, 8/10/12-bit |
| `processing/restore.js` | `luxacris/web_restore.py` | Apache-2.0 | Restore, plain path, luma and chroma, translated pass by pass from the player's GLSL, or its luma passes alone (Restore luma only, the gate's step); its own size limit: its feature maps must fit one storage buffer binding of the device (else Off · this video is too large for Restore on this GPU) |
| `processing/double.js` | `luxacris/web_double.py` | Apache-2.0 | Double, the clean model's plain path, translated pass by pass from the player's GLSL |
| `processing/upscale.js` | `luxacris/web_rescale.py` | GPL-3.0-only | Upscale for enlargement |
| `processing/downscale.js` | `luxacris/web_rescale.py` | GPL-3.0-only | Downscale for reduction |
| `processing/sharpen.js` | `luxacris/web_sharpen.py` | Apache-2.0 | Sharpen, the player's OUTPUT pass for an SDR output, one module per strength, translated from the player's GLSL |

**Restore, Double and Sharpen are translations.** Each pass the player's generator writes for mpv
(`luxacris.rca.glsl.plan`, `luxacris.doubler.shader.plan`, `luxacris.sharpen.generate`: the text the
player's shader file holds) is translated to one WGSL compute module by `luxacris/web_glsl.py`
(Apache-2.0). It maps the small GLSL subset the generators emit (object-like and function-like
`#define`s, one-line helpers, shared tiles, declarations, constructors, `?:` as `select`, swizzle
updates one component at a time, fp16 packing, bit casts, barriers, `for`/`if`/`else` with a block
or one simple statement; tables of literals go to module scope) and raises `Untranslatable` on: another
preprocessor line or block construct (`while`, `switch`, `struct`); a one-statement body that is itself
`if`, `for`, `else` or a loop (WGSL needs its braces, and a dangling `else` would change its `if`); a macro called with the wrong
number of arguments or one that expands without end; GLSL left over after the mapping (a GLSL
type, `gl_*` other than the invocation IDs, a texture access); a call to a function that is
not a WGSL builtin with the GLSL meaning (`round` is not one: WGSL rounds halves to even), a type, a
helper of the pass or one of the caller's glue names; a name nothing declares (so a new macro or
function of the player's glue stops it); a name the translation or the caller's prelude reserves;
a table of literals whose name the pass declares again. An object-like macro is applied in the whole
pass, before its `#define` too. Only the glue is the browser's own, as mpv's
is the player's: the planes are storage buffers in code units, the plane sizes and Restore's
strength (the preset's SDR `rca_sigma`, the player's `PRESETS`) are uniforms, and the restored luma
the chroma net reads is the luma output (in the player, the copy `RCA Y guide` saves). Each caller
passes the exact glue names its prelude defines (Restore: `LOADPIX`, `STOREPIX` for luma, `LOADC`,
`LOADY`, `STOREC` for chroma, and the feature maps `FA`, `FB`; Double: `LOADPIX`, `STOREPIX`, `FA`,
`FB`; Sharpen: `LOADRAW`, `STORE`). Sharpen's glue is mpv's around an OUTPUT hook: its read of the
hooked texture (`texelFetch` of `HOOKED_raw` times `HOOKED_mul`) is a read of the shown picture, its
`imageStore` into `out_image` a store into the next picture, `HOOKED_size` a uniform; it keeps the
player's fp16 rounding of what it stores (the pictures are 16-bit float, as mpv's). `web_sharpen`
refuses a pass with a directive other than `HOOK`, `BIND`, `DESC` and `COMPUTE` (`WHEN`, `SAVE`,
`WIDTH`, `HEIGHT`, `COMPONENTS` change when it runs, where it writes or its size; leading blanks
included, as mpv reads them), a hook other than `OUTPUT` alone, another bound texture, a block other
than one thread per pixel, a read of anything but the hooked texture or of another level than 0, an
image access other than its store, or not exactly one `void hook()`, each read with the pass's
macros expanded. `web_restore` also refuses a plan entry with keys other than `name`, `src` and `groups`
(another workgroup shape, weights in buffers) or a grid other than the browser's dispatch
(⌈⌈n / r⌉ / 8⌉ workgroups of 8×8 per plane side). The arithmetic is the player's, in 32-bit float;
the planes stay 32-bit float, where mpv stores each hook's output as 16-bit float (decided for
fidelity; fp16 planes would be faster on GPUs with double-rate fp16, unmeasured, and the "too slow"
gate turns Restore off there rather than degrading it). When a Restore pass cannot be translated, `restore.js` has no passes
and the reason, Restore is "Off · not available in the browser in this version" on every page, and
`python -m luxacris.browser_shaders` names the pass and exits 1; nothing else stands in for it
(`tests/test_no_silent_fallbacks.py`). The translation does not check the types of expressions or
WGSL's operator grammar and uniform control flow: the browser compiles every pass in
`tests/test_browser_processing_gpu.py`.

What the routine tests detect when the player's Sharpen changes: its pass, a strength's parameters
or its SDR thresholds (the checked-in script is stale), glue the browser's was not written for
(Sharpen off, so stale too).

What the routine tests detect when the player's Restore changes: a pass's text, the weights, the
strengths, a new or removed pass (the checked-in script is stale); a plan entry the browser does not
run (Restore off, so stale too); the player's glue around the passes, pinned in
`tests/test_browser_shaders.py` (the loads and stores with their scale per bit depth and fp16
rounding, the plane sizes, the strength, the chroma guide `RCA_GUIDE`), the `RCA Y guide` hook (a
copy of the luma after the luma net, before the chroma net) and each hook's grid and workgroup
size. A failure there says "review the browser glue": the prelude and `GLUE` in
`luxacris/web_restore.py` are written for that text and are reviewed by hand.

`python -m luxacris.browser_shaders` rewrites them (`--check` reports stale ones);
`tests/test_browser_shaders.py` fails when a checked-in script differs from its generator or
its header is not its licence, so a change to the player's Restore or Double GLSL, weights or
strengths fails it until the scripts are generated again. The Deband and Denoise scripts carry no comments beyond their
headers, and their names, in the scripts and in their generators, are short neutral tokens: the test fails on any
other name not on its list of WebGPU, JavaScript and Python words. Matrix
cores are not available to WebGPU, so Restore and Double run their plain paths.

**Denoise** runs both levels as the player's passes do, without Temporal, at the source size, on the planes the
page unpacks. Temporal does not run in the page: it reads the next frame, and the page has only the frame being
presented (the user guide says so). The constants and the levels come from the player's generator; a change to
the player's passes or to the page's script fails `tests/test_browser_shaders.py` (its pin of both texts) until
the two are compared again on the same frames (Limits). Denoise needs more workgroup memory than WebGPU's
default, so the device also asks for the adapter's `maxComputeWorkgroupStorageSize`; on an adapter with less,
Denoise is Off · the GPU could not run it.

With **Rescale** on, the popup names the chain running on the video. Upscale enlarges through
1.6× inclusive. Above that on both axes, Double runs first where its timing fits. Downscale
shrinks the doubled picture below 2×, Double alone supplies 2×, and Upscale enlarges above 2×.
When the complete chain with Double is too slow, the row names it and the page times Upscale from the source.
If the final scaler is off, the row identifies the remaining picture as Bilinear when other stages draw,
or Browser scaling when the page shows its original video. Downscale also runs when the original shrinks on both axes, each above the player's lower
limit (0.1429×). At 1:1 the row reads **On · Not needed (1:1)**. The browser supplies the
decoded RGB picture and its chroma. The desktop players offer the pipeline editor.
An existing site that had Double on has Rescale on.

Double's feature maps need storage buffers of
64 bytes per source pixel, so the device asks for the adapter's buffer limits; a video whose
maps exceed the adapter's largest storage-buffer binding is "Off · this video is too large for
Double on this GPU".

## The per-machine gate

The fitted picture and visible crop share one device-pixel grid. Upscale and Downscale draw
the whole fitted picture. The crop and both raster sizes come from the fitted extents. Moving
the video changes only its screen origin. The canvas has the visible device-pixel dimensions
and the CSS dimensions that cover the video inside its container, including positive scale or zoom.
The browser’s compositor handles pinch zoom and any remaining fractional CSS placement with its
usual sampling. At layout 1:1 during a pinch the Rescale row reads “On · Browser scaling (pinch zoom)”. A turned, skewed or mirrored video or ancestor shows the original video with
the transform reason. A collapsed box reports “Off · the picture has no visible size” until selection drops it. An unresolved picture position reports “Off · the picture position cannot be matched”.

Before a chain runs, the content script times it on a synthetic frame at the video's
size (`LuxAcrisChain.time`: 4 warm-up frames, then the median of 24, by timestamp queries
when the device has them, else submit-to-done wall time). A browser rounds that clock (Chrome
and Edge without their developer features: to steps of 0.065536 ms, measured on the test GPU),
so a frame shorter than a step can read 0: a run in which no frame reads longer reads as the
smallest step between the run's own timestamps (at least the nanosecond they count in), never
as no time. Only an error the GPU reports is a failure. The whole chain the site's settings ask
for is timed first. **Fit to this GPU**, a choice of the site's like the stages (`gpuFit`, the
players' two choices and words, Auto by default as in the players; the popup's last row),
decides what runs:

- **Auto** runs the whole chain where it fits the frame interval. Where it does not, it steps
  down as Fit to this GPU does in the players (`luxacris/quality_tiers.py`,
  [local-player-design.md](../local-player-design.md) 11.20), with the players' steps the page's
  stages have, in the players' order (`STEPS` in `logic.js`, which `tests/test_browser_shaders.py`
  checks against `quality_tiers.LADDER`): Restore luma only (its luma net alone; the chroma stays
  as read), Restore off, Upscale from the source in place of Double's chain, Bilinear in place of
  Downscale (the players' step puts Mitchell there), Sharpen off, Deband off (the players' step
  puts mpv's built-in debanding there; the page has none). As shipped, the players do not give up
  Denoise, the levels or Upscale (Denoise off is an optional step, off as shipped): frames drop
  there instead. Auto on the page turns them off after every step, the later in the chain first:
  the levels, then Upscale, then Denoise. The gate adds the steps one by one in that order (the
  players' first combinations: Restore luma only, then Restore off, and so on) until the chain
  fits; then each step before the last one added is left out again, from the last back, where the
  chain still fits without it. So the steps taken are the first combination in the players' order
  whose chain fits, where no step adds time. The whole chain is timed at the screen's size first
  (and again at the size drawn where that reading does not fit); a step's chain only at the size
  drawn, which decides; each step that changes the chain costs at most two timings, and a shortfall
  Restore luma only covers costs one timing after the whole chain's. A step that changes nothing on
  this chain is passed over. Not on the page: the players' steps for
  Dither and Chroma (no such stages), for Denoise's Temporal (it does not run here), Double Max's
  (the page runs Double Movie alone) and Double Stream's (another model, which would take Restore's
  luma net's place; not in the extension), and the step up (Double Max).
- **Keep my choices** runs the chain as chosen and gives nothing up for time, drawing it at each
  presented frame however late the GPU makes it; where its reading is over the interval, the row
  says frames drop, and Rescale's row adds `(frames drop)` while Double runs, as in the players.

In both, a stage that cannot run here is off with its reason, and the gate decides again without it:
it is never a step for time, nor a reason to give up another stage. The row says the players' Fit to this
GPU value (`quality_tiers.value`): `Auto`, `Auto · measuring…`, `Auto · N steps down` (the steps
taken for time), `Keep my choices`, `Keep my choices · frames drop`, and `Auto · held while
Compare original is on` or `Keep my choices · held while Compare original is on`.

The key records the adapter, browser version, source dimensions, stages and presets, and the
dimensions the timing covers: the visible target (the canvas drawn), for plane stages and the
levels alone too; scalers also the whole fitted dimensions. Chains containing Downscale
are timed at the drawn dimensions and reuse a reading only for those dimensions. For the other
chains the gate can time a larger target up to the screen dimensions. A passing reading covers sizes no larger on any axis,
and a slow reading covers sizes no smaller on any axis, at the current frame interval. A larger
target that fails or is too slow cannot disable a smaller picture: the chain is then timed at the
size drawn. An uncovered layout gets its own reading. An entry is `{ms, at}` (`at`: when, in ms
since 1970). What cannot be made here is kept apart from the timings, `{fail, at}`, for a day,
with what failed. A stage that cannot be made (its own throw, or an out-of-memory or validation
error the device reports while it is made, read in error scopes of its own) is kept under a key of
its own (its stage and preset, `|failed@` and the size its chain was drawn at): it is off with its
reason in every chain drawn at that size. A chain whose own buffers cannot be made (an error no
stage's scopes read) is kept beside its timing (its key and `|failed`): in that chain only its last
stage is off with the reason (a scaler after Double: Double's chain), and every other chain, that
stage alone among them, is still tried. The chain that failed is destroyed. A chain the gate chose
that cannot be made when it is to run is kept so too, and the gate decides again without it: one
stage fewer each time, so the search ends. A timing too
slow for the video is timed again after a day, any timing after 30 days; an older store's
failure among the timings is timed again; entries past 30 days are dropped and at most 200 are
kept. **Time again** in the popup clears them all and the open pages time again at once.

One candidate is prepared at a time. A layout change during preparation requests the latest
layout. Only a current decision can replace the chain. Source and settings changes recheck
the video before drawing resumes.

The frame interval is the median `mediaTime` step of the presented frames, divided by the
playback rate. Until three steps are known (a paused video) nothing counts as too slow. With
Auto, a stage given up is off with "Off · too slow on this GPU (x ms per frame)", x the time of
the chain that did not fit with it; Restore luma only reads "On · luma only for this GPU" (the
players' words). Where a decision finds the chain drawn over the interval (with Auto), that chain
stops drawing at once, before its replacement is timed or made: the page's own picture shows until
the new chain is made. Otherwise the chain drawn goes on while the next one is timed or made. Under
Compare original a new interval decides nothing, and when it ends the gate decides again; a resize,
a settings change or Time again under it still time and rebuild. There is no fixed budget: each
machine's own measurement decides.
The interval is checked again after 4 and 13 frames and every 240 frames after, and measured
again from scratch after a change of playback rate.

## Playback info and screenshots

The popup's Playback info and its two shots are the players' (Playback info, I; Video ▸ Screenshots) where the page
has what they need, in the players' words (`logic.js` `infoLines`, `shotName`; `tests/test_browser_words.py` runs them
against the players' own functions).

- **Playback info**: one line each, refreshed with the popup's one-second poll, from the report of the document
  shown (`content.js` `report`), in the players' order. Input: the frame's size, `(shown w×h)` where its display size
  differs, and its pixel format as bit depth and chroma, all read with the frame and dropped when the source changes
  (`onSource`), and the source's own rate (`L.sourceRate`: the frames over their media time, a frame the page missed
  counted as the frames its step spans; media time, so the playback speed leaves it). Then Compare original's line
  (`Compare: original picture, effects off`, the players'), else Fit to this GPU: the row's value, the gate's reading
  of the chain drawn or held (`readingAt`, which the gate reads too, `reading`) against the playback's frame interval
  (`frameMs`, the gate's budget) at the playback's rate (the source's times the speed), and the size it was timed at
  where that is not the size drawn (`gpuAt`: the gate times a chain at the screen's size first and reads that for a
  smaller picture). Output (SDR and the canvas format's depth) and Renderer (WebGPU and the adapter: its description,
  else the vendor and architecture the browser gives, which is all a browser without its developer features gives)
  only while the processed picture is drawn or held (the report's `shown`). The players' other lines are about what the
  page does not have (the container, codec and decoder, the HDR signal and the display, dropped frames, mpv, audio).
- **What the page shows** is the draw's to say: each draw records it (`Session.shown`: the processed picture, or under
  Compare original the page's own with the chain held, `at` its layout; null where it draws nothing), and `hide`
  clears it. A shot asks for a draw first, so the same decision (the layout, the covering cases, protected video)
  says whether there is a picture to take and which; Compare original turned on records it at once, also while
  paused.
- **Screenshots**: Screenshot without subtitles takes the picture shown; Screenshots original and processed takes
  both. `shot(pair)` reads one frame (`VideoFrame`) and the time in the video in the task of that draw, and the
  document's title (its media session's, else `document.title`) and address. The processed picture: the chain drawn
  encodes that frame with the draw's view on a WebGPU `OffscreenCanvas` of the page canvas's size and format, in one
  task between its own error scopes (a build's scopes stay paired), and the browser draws its bitmap into an 8-bit 2D
  canvas (`render`); no pixel is converted on the page's thread. The original: the browser's 2D canvas draws the
  frame's visible part at that size. Both are PNG (`convertToBlob`), returned to the popup as ArrayBuffers through
  `executeScript`. The popup names them (`shotName`: that title, else the host and the last part of the address; the
  time; ` original`, ` processed`) and clicks a download link for each: no `downloads` permission, nothing uploaded.
  It says it handed them to the browser's downloads; where they land, under which name (the browser numbers a name
  its folder holds, each file on its own) and whether the viewer cancelled, it cannot see. One that cannot be made
  says why (`Screenshot failed · …`, a pair `Screenshot pair failed (both) · …`, the players' words).
- Not offered: Screenshot (with subtitles: subtitles and controls on a page are drawn over the picture, by the site
  or the browser, and are not in the chain's picture; only a capture of the tab's screen would hold them, with the
  site's controls), JPEG, HDR and the folder (the players' windows' choices; the browser decides where downloads
  go). In a private window the shots are off with the reason: in Edge and Chrome the popup runs in the normal
  profile, so its download would go into the normal windows' download list. A CSS filter the site puts on the video
  is in neither picture (the canvas is drawn without it too; Compare original shows it).
- Measured on the RX 9070 XT, Chrome and Edge, 2026-12-11: the processed shot equals the page's processed picture
  bit for bit at 1:1, enlarged (Upscale, Double then Downscale) and reduced (Downscale with Sharpen), with the levels,
  on a 16-bit float and an 8-bit canvas, but that in Chrome two draws of one frame with Deband and Sharpen differed in
  one pixel by one level in 2 of 6 runs (Edge 0 of 6); the original equals the page's own picture at 1:1, and so does
  the single shot under Compare original. Where the page scales the video, the 2D canvas's scaling is not the
  compositor's: up to 40 levels apart at sharp edges, under 1 level on average (the browser's default smoothing, the
  closest of its settings). A shot while playing (pair, levels at 30 fps) left the processed draws 33 ms apart as
  before, at most 59 ms (before the shot, up to 51 ms); a pair took about 62 ms at 1920×1080 and 190 ms at
  3840×2160.

## Tests

- `node --test tests/extension.test.cjs`: the decisions (settings, fit, colours, the gate and its steps in the
  players' order and their timings, Keep my choices, the Fit to this GPU row, Restore luma only and its row, the
  chroma after a stage that writes the luma alone, a timing of the rounded clock, a stage that cannot be made named
  and kept apart, a chain whose own buffers cannot be made kept with that chain, a late chain stopped at once (also
  where its replacement was timed before), a step's chain timed at the size drawn, Compare original holding the
  decision),
  the content script over fake WebGPU (each guard case, the gate and its re-timing, error
  scopes and GPU errors, one build at a time, Double's enlargement rule, the measured sizes of Sharpen and Rescale, the controls, subtitles, transform and
  picture-in-picture cases, Compare original and its return to the same chain, layout changes, unloading, turning off;
  Denoise's settings, its order and its grid and scales per size and bit depth; Restore's size check against the
  feature maps it makes and the device's limit, its bindings and passes per plane, Auto by the video's size
  and the Auto choice's label in the popup, a change between choices that run the same), the real chain over a fake
  WebGPU device that records its passes (an output stage's pictures, the copy to the canvas, where
  the timestamps go, the size the gate draws at), the registration, on-demand stage scripts, the
  service worker and the popup; Playback info's lines and the source's rate, and the shots (the picture shown and
  the frame's time, the chain's picture on a canvas of the page canvas's size and format, the original's visible
  part, the refusals and their reasons, a shot's own GPU error stopping nothing, the names, the downloads, off in a
  private window).
- `tests/test_browser_words.py` (routine): Playback info's Input, Compare, Output and timing words and a shot's
  file name are the players' (`picture_status`, `player_passes`, `quality_tiers`, `local_media.stream_name`,
  `view_math.screenshot_path` in a short folder), the page's functions run in Node.js.
- `tests/test_extension_pages.py` (integration, Chrome and Edge): on a processed page the popup's Playback info
  lines, and its shots downloaded into the test's folder, named as the players name theirs, the processed one
  equal to the page's picture, the original and the single shot under Compare original to the page's own.
- `tests/test_browser_shaders.py` (routine): the scripts are current and correctly licensed;
  Deband's names are neutral; Restore's script is the player's passes translated, in the player's
  order; a change to the player's Restore GLSL, weights or strengths makes it stale; the player's
  glue, guide hook and dispatch are pinned (above), and a clamped store, another chroma guide or
  code scale, workgroup shape or grid, or a missing guide hook each fails. Sharpen's script is the
  pass the player writes for an SDR output, translated, one per strength; a change to its pass,
  parameters or thresholds makes it stale; glue or directives it was not written for keep it off
  with the reason. Denoise's names are neutral, its levels are the players', and its script is pinned with the
  player's passes. The gate's steps are the players' in their order, Restore luma only's row is the players' words,
  and Fit to this GPU's choices are the players'.
- `tests/test_web_glsl.py` (routine): each construct of the translation, and a refusal for the
  others, for unknown and reserved names and for a shadowed table of literals.
- `tests/test_no_silent_fallbacks.py` (routine): a Restore or Sharpen pass that cannot be translated
  leaves no passes and the reason in the script.
- `tests/test_browser_processing_gpu.py` (integration): headless Chrome on the real GPU with a
  throw-away profile (`tests/headless_browser.py`), the test page
  `tests/data/browser/processing.html` and synthetic clips from 127.0.0.1; the chain on, the
  letterbox kept, the focused document's B key and its Original or Processed message, Double with Deband on an enlarged video (and off at its own size), Sharpen after
  Deband and the levels (timed with a visible target) and alone (the plain picture within a few
  codes, its edges steeper by more than 5 %), Sharpen's pass of each strength on a 203×117 picture against the player's pass computed on
  the CPU (`_sharpen_model`), Restore on 3840×2160 planes tiled from its golden input and on a
  3840×2160 video, Restore luma only at 8, 10 and 12 bits (the luma Restore's own bit for bit, no chroma
  written; in a chain before Deband, Double and the scalers, the picture a reference stage's that copies the chroma
  it read), the gate stepping Restore down to its luma net and giving it up before Deband, Keep my choices drawing
  the chain whole with frames drop said, the late chain not drawn while Restore luma only is timed or made (chains
  held over the measured time, so the gate steps down as on a slower GPU), a step's chain timed at the size drawn
  only, a Restore that the GPU cannot make named and off with its reason, a chain of Restore and Deband that cannot
  be made giving up Deband in that chain only (Deband alone still runs), and, in Chrome and Edge without their developer features (the clock rounded),
  the levels alone timed 40 times, never as no time, Denoise's two levels on noisy planes (through the device the chain opens) and first
  on a video before Restore, a plane stage that changes nothing leaving the picture as shown on an H.264 and a VP9
  clip, the levels on the page and the players' shader in our mpv against their
  definition and each other on the same frame, on an SDR output and a PQ one, and the guard cases (Clear Key media keys, a second origin without
  CORS, a PQ-tagged clip, no WebGPU). `scripts/test_impact.py` routes changes to the extension's
  processing, its generators and the player's Restore, Double, Sharpen and Denoise to it.
- `tests/test_firefox_extension.py` (hidden desktop): a windowed Firefox with a throw-away profile on a
  hidden Win32 desktop (headless Firefox has no GPU process, so no WebGPU); on the same test page an
  SDR, a PQ and an HLG clip each stay off with the colours reason, with no canvas shown and
  `bgra8unorm` as the canvas format. Only for this test, the GPU process's sandbox is off
  (`security.sandbox.gpu.level` 0): with it, Firefox's GPU process does not start on that desktop.
- A manual check, not part of the suite: the WGSL against mpv on the same frames, and the timings.

## Limits

- Chrome and Edge on Windows; Edge in a visible window was not measured.
- Not in Firefox. Its `VideoFrame.colorSpace` is empty (SDR, PQ and HLG clips; checked on each run
  by `tests/test_firefox_extension.py`), so HDR cannot be told apart and every video stays off
  ("Colours not reported", above); the popup disables the switch with `PROCESSING_OFF` (`shared.js`).
  Measured once by hand in Firefox 159.0.1 (2026-11-05, RX 9070 XT) before that rule: the chain and
  its stages (Restore, Deband, the levels, Double) ran on the 8-bit canvas (12 frames at 30 fps,
  letterbox kept), a BT.2020 SDR clip's colour space was empty too, and `adapter.info` was empty, so
  Firefox's gate entries would be told apart only by the browser and its version, not by the GPU.
- Cross-origin iframes run their own copy and are processed only when the user turned on
  that frame's own site ("The popup's site"). A frame is listed by its `src`: one that went on to
  another site is listed under the first, whose access does not reach it, and stays off.
- The whole path was measured on 8-bit video; the stages alone also on 10-bit planes. 12-bit
  video uses the same code with scaled code units, not measured.
- On the test GPU (RX 9070 XT, Chrome) the chain costs 0.17–0.28 ms with Deband at 1920×1080, and
  12.5 ms with Double from 1920×1080; with Restore 0.41–0.46 ms at 1280×720 and
  0.87–0.92 ms at 1920×1080, computing in 32-bit float as the player's passes do. Sharpen adds
  0.12 ms drawn at 1920×1080 and 0.18 ms at 3840×2160 (a 1080p video; the chain without stages
  0.014 and 0.063 ms, with Sharpen 0.13 and 0.24 ms; median of five gate timings, 2026-11-07).
- Restore above 1080p, on the same GPU in Chrome and Edge 158 (either strength, three timings of the gate's
  bench each, 2026-12-06): the chain costs 0.92–0.96 ms at 1920×1080, 1.61–1.65 ms at 2560×1440 and
  3.71–3.80 ms at 3840×2160 (without stages 0.026–0.048, 0.0447–0.0451 and 0.0979–0.0994 ms). Its two
  feature maps take 66.4 MB each at 3840×2160. The adapter's storage binding limit, which the device asks
  for, is 2 GiB in both browsers; WebGPU's smallest, 128 MiB, holds a map up to ⌈w/2⌉ × ⌈h/2⌉ = 2048² cells
  (5K at 16:9). Every stage's chain is also held to the device's largest texture side, 8192 pixels (WebGPU's
  default, which the page does not raise): a wider or taller picture is refused by the GPU (Off · the GPU
  could not run it).
- Sharpen has no HDR amount on the page. HDR video stays off.
- Sharpen's pass in the browser against the player's pass computed on the CPU (rings, a checker and
  fine noise, 203×117, each strength): max 0.00049, mean 0.00008, under one fp16 step at 1.0; a
  5 % larger amount would differ by 0.005–0.007. Its input is the picture as the browser shows it
  (the browser's chroma upsampling, conversion and scaling), not mpv's: the two players' outputs
  were not compared on the same frames.
- Restore in the browser against the player's passes run as they are (the same GLSL in an
  offscreen OpenGL context, the same planes; six frames, 640×360 to 1920×1080, 8- and 10-bit, both
  presets): max 0.024 8-bit codes on luma and 0.018 on chroma, PSNR 108.9 dB or more; against the
  planes mpv stores (16-bit float) max 0.12, mean 0.013–0.024.
- Denoise in the browser against the player's Denoise on the same planes, the page given the samples the player's
  planes hold and the player's output planes read back as the player holds them (six 1920×1080 and 1440×1080
  frames of film grain and low-light digital video, 8-bit, two of them also at 10 bits; both levels; RX 9070 XT,
  Chrome, 2026-12-06): the page's output equals the player's, both as stored, on 98.5-100 % of the luma samples and
  99.3-100 % of the colour samples, at 8 and 10 bits; the rest are one stored step apart, rarely two, at most
  0.0005 codes on average. Each side gave the same output twice. Wherever the player changes a plane, the page
  makes the same change, but for a handful of colour samples on one frame. No video element reached the 10-bit
  path in these browsers. On decoded video the page's planes come from the browser, in one of two ways. VP9 and
  AV1 that the graphics card decodes reach the page as decoded (within 0.0002 codes RMS of the file's planes;
  Chrome and Edge alike): there, on VP9 files whose colour is marked centre-sited, the page's change differs from
  the player's by 0.007-0.032 codes mean on luma and 0.009-0.018 on the colour of colour frames (AV1 was not
  compared with the player). H.264, and VP9 or AV1 the browser decodes itself, reach it converted to RGB (luma
  0.19-0.33 codes RMS from the file's, colour 0.26-0.56 on colour frames): there, with the level that removes grain,
  the luma change differs from the player's by 0.10-0.14 codes mean, and the colour change on colour noise is
  smaller than the player's (0.03-0.14 against 0.10-0.25 codes). On both, at the picture's size, enlarged or
  reduced by the browser or by Rescale, and after Double, a plane stage that changes nothing leaves the picture as
  it is shown: unchanged where the browser's sampling shows it, within one half-float step where Rescale reads
  it.
  Cost, either level: 0.64 ms at 1280×720, 1.3 ms at 1920×1080, 4.9 ms at 3840×2160
  (the chain without stages 0.013-0.094 ms; three gate timings each, the same card and day).
- Deband in the browser matches the player's Deband on 10-bit planes at 640×360 and 1920×1080
  (coded and clean bands, and a scene of ramps and rings): mean ≤ 0.024, p99 ≤ 0.062, max ≤ 0.069
  8-bit codes, which is the player's 16-bit float output plane.
