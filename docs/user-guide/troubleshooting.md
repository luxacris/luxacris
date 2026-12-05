# Diagnostics and troubleshooting

The players say what they do: every Post-processing row shows what runs, and a step that cannot run is
off and says why. This page shows where to look when something goes wrong, and what to try.

- [Where to look](#where-to-look)
- [Common problems](#common-problems):
  [A web page does not open](#a-web-page-does-not-open) ·
  [A video needs my account](#a-video-needs-my-account) ·
  [Frames drop, or the picture stutters](#frames-drop-or-the-picture-stutters) ·
  [A step stays off](#a-step-stays-off) ·
  [The screen goes black for a moment](#the-screen-goes-black-for-a-moment) ·
  [HDR looks wrong](#hdr-looks-wrong) ·
  [No sound from the receiver or TV](#no-sound-from-the-receiver-or-tv) ·
  [No subtitles](#no-subtitles) ·
  [The YouTube switch does nothing, or says the player is not found](#the-youtube-switch-does-nothing-or-says-the-player-is-not-found) ·
  [The player does not start, or closes](#the-player-does-not-start-or-closes)
- Back to the [user guide](../user-guide.md#contents)

## Where to look

- **The row itself.** A Post-processing, HDR or Audio row that reads "too slow on this GPU",
  "Preparing for this GPU…" or "Off · …" gives its reason there. The page it opens says more.
- **Messages on the picture.** What the player is doing appears at the top left of the picture (on
  the home page, at its foot). When a video cannot open, a red banner says why, with **Show log**.
- **Playback info** (press **I**). What plays and how: the input, each processing step, the output to
  the display, the renderer and decoder, dropped frames and the time each frame takes on the graphics
  card, and the audio. [The I overlay](../user-guide.md#the-i-overlay-what-is-playing-and-how)
  explains each line.
- **The Playback log** (right-click ▸ **Playback log**). mpv's warnings and errors and the player's
  own lines for this session. **Copy** and **Save…** write them without web addresses and searches
  and replace an ordinary YouTube address with its video ID. A private or unclassified browser
  video appears as `<hidden>`. **Open log folder** shows the log files.
- **Save diagnostics…** (the local player: right-click the video or the home page). A text file to
  attach to a bug report: Windows, the graphics card and driver, the displays, the decoder, what the
  player processes and how long each step takes, dropped frames, your settings and recent warnings. It
  leaves out file and folder names, web addresses, searches and video IDs and your user name.
- **The log files.** `%LOCALAPPDATA%\LuxAcris\Logs` holds `local.log` (the local player),
  `youtube.log` (the browser player) and `overlay.log` (where the browser player showed its picture in
  the YouTube page, and why it hid it). They survive a crash or a freeze. When a player cannot start
  or closes unexpectedly, its message names `startup-error.txt` (the browser player) or
  `startup-error-local.txt` there: its last error output, without file and folder names, web
  addresses, searches or your user name.

To report a problem, see [CONTRIBUTING.md](../../CONTRIBUTING.md#report-a-bug).

## Common problems

### A web page does not open

- **yt-dlp is missing or out of date.** Sites change often, and an old yt-dlp stops working.
  - No yt-dlp: **Download yt-dlp…** in the local player (**Video ▸ Addresses ▸ yt-dlp**) or in
    **Browser setup**.
  - The copy the player downloaded: **Video ▸ Addresses ▸ yt-dlp ▸ Update** in the local player. The
    browser player updates it once a week by itself while **Browser setup ▸ More options ▸ Keep the
    downloaded yt-dlp and Deno up to date** is on (the default).
  - Your own copy: update it yourself.
- **The page needs a JavaScript runtime.** The message says so. Use **Download Deno…** in the same
  places, or put your own `deno.exe` on PATH. With the yt-dlp the player downloaded, the next page or
  video uses a new Deno; with another yt-dlp or your own yt-dlp config, the player's next start does.
- **The video is private, removed, age-restricted or not available in your country.** The message says
  which, as far as the site tells. Videos that need an account can use a sign-in (below). Access is
  not promised either way.
- **Video with DRM** (the big streaming services) cannot play.

The Playback log has yt-dlp's own words.

### A video needs my account

Both sign-ins are off by default.

- In the local player: **Video ▸ Addresses ▸ Browser sign-in**, for the sites you list. A browser that
  is open may lock its cookies: close it, or choose another.
- On YouTube in the browser: the gear menu's **Quality ▸ Use my browser sign-in**. "Allow the browser
  sign-in first" means the extension has no access to cookies yet: allow **Browser sign-in** in its
  toolbar menu, then turn the switch on again. "Sign in to YouTube
  in this browser first" means the extension saw no account cookies: sign in on youtube.com and check
  that the extension's site access includes it.

What each one shares: [PRIVACY.md](../../PRIVACY.md#sign-in-and-cookies).

### Frames drop, or the picture stutters

- Leave **Fit to this GPU** on **Auto**. It gives up the step that costs the least quality when the
  graphics card cannot keep up, and the row says which.
- The **Frames** line of Playback info (I) counts dropped frames and shows the time a frame takes.
- Turn off the heavy steps you turned on yourself, such as Motion, Noise reduction and your own
  shaders (**Post-processing ▸ Your shaders**), or choose Double Movie in place of Double Max.
- Turning off **Rescale** scales the picture plainly, the lightest choice.
- High playback speeds of 4K video can exceed what the decoder or the graphics card can do.

### A step stays off

Its row says why. "Preparing for this GPU…" means its shader is being compiled once for your graphics
card; it turns on when ready. "Not needed" means it has nothing to do for this video and display.
**Compare** (B) turns everything off on purpose: press B again.

### The screen goes black for a moment

A TV or monitor goes black while it switches between HDR and SDR or to another refresh rate. The picture
follows once it has. When the player switches the refresh rate (**Video ▸ Refresh rate**), **Pause
while the TV switches** on the same page holds the video meanwhile.
If the graphics driver resets, the player starts a new renderer and goes on at the same place.

### HDR looks wrong

The **HDR** menu's first line says what the display receives. **HDR ▸ Tone mapping by** chooses
whether the player or the display maps HDR to the display's brightness, and **HDR ▸ SDR video** how SDR
video looks on an HDR display. [HDR and tone mapping](../user-guide.md#hdr-and-tone-mapping) has the
details.

### No sound from the receiver or TV

- **Audio ▸ Passthrough (HDMI)** sends Dolby and DTS to a receiver; it needs **Audio ▸ Exclusive mode**,
  which it turns on itself.
- A receiver that misses the first second after a pause: **Audio ▸ Keep receiver awake**.
- **Audio ▸ Restart audio output** starts the audio output again.

The Audio line of Playback info (I) shows what actually happens.

### No subtitles

Availability depends on the video. Load a subtitle file with **Subtitles ▸ Load subtitles…**, or drop
it on the window.

### The YouTube switch does nothing, or says the player is not found

- Refresh the YouTube tab. After an update, click **Reload** on the extension's card first.
- Make sure the browser connection for this browser was chosen when installing. If not, run the
  installer again and choose it.
- "The desktop player did not respond" means the player did not start in time: open
  **Lux Acris for the browser** from the Start menu, then turn the switch on again.

### The player does not start, or closes

- Start it again: a crash or freeze leaves its log in `%LOCALAPPDATA%\LuxAcris\Logs`.
- If the graphics driver is the problem, update it from the vendor of your graphics card.
- To test without Vulkan or without hardware decoding, set the environment variable
  `LUXACRIS_GPU_API=d3d11` or `LUXACRIS_HWDEC=no` before starting the player
  ([COMPATIBILITY.md](../../COMPATIBILITY.md#driver-troubleshooting)).
