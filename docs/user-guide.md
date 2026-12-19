# Lux Acris user guide

Lux Acris is a video player for Windows with GPU picture processing. It comes as
two players that look and work alike:

- **Lux Acris** plays your own files: films, series folders, remuxes,
  Blu-ray and DVD folders or images. This guide mostly shows it.
- **Lux Acris for the browser** is the browser player and its browser
  extension for Edge, Chrome and Firefox. The player plays a web video from its URL, on
  its own or driven from YouTube through the extension; on other sites the
  extension processes the picture in the page in Edge and Chrome.

Installing, updating and removing the players: [Installing Lux Acris](user-guide/install.md).
When something goes wrong: [Diagnostics and troubleshooting](user-guide/troubleshooting.md).

## Contents

- [Before you start](#before-you-start): [Web videos and yt-dlp](#web-videos-and-yt-dlp) · [Discs](#discs)
- [Start playing](#start-playing): [The Local Player](#the-local-player) ·
  [Web addresses and streams](#web-addresses-and-streams) · [The browser player](#the-browser-player) ·
  [From the browser (Edge, Chrome or Firefox)](#from-the-browser-edge-chrome-or-firefox)
- [The main screen](#the-main-screen): [The right-click menu](#the-right-click-menu) ·
  [Screenshots](#screenshots) · [Processed copy](#processed-copy) · [The window](#the-window) · [Save diagnostics](#save-diagnostics) ·
  [This guide and About](#this-guide-and-about) · [Messages and errors](#messages-and-errors) ·
  [The Playback log](#the-playback-log)
- [The menus](#the-menus)
- [Picture settings](#picture-settings): [The Post-processing rows](#the-post-processing-rows) ·
  [Choices per video](#choices-per-video) · [Presets](#presets) ·
  [Preparing a step for this GPU](#preparing-a-step-for-this-gpu)
- [HDR, colour and the display](#hdr-colour-and-the-display):
  [HDR and tone mapping](#hdr-and-tone-mapping) ·
  [Dolby Vision without its metadata](#dolby-vision-without-its-metadata) ·
  [Measure scenes ahead](#measure-scenes-ahead) · [Colour profile](#colour-profile) ·
  [Refresh rate](#refresh-rate) · [Sync to the display](#sync-to-the-display) ·
  [Windows HDR for HDR video](#windows-hdr-for-hdr-video) ·
  [SDR video on an HDR display](#sdr-video-on-an-hdr-display)
- [The I overlay: what is playing, and how](#the-i-overlay-what-is-playing-and-how)
- [Playlists and folders](#playlists-and-folders)
- [Subtitles and audio](#subtitles-and-audio): [Subtitles](#subtitles) · [Audio](#audio)
- [The browser player window](#the-browser-player-window)
- [Videos from the browser](#videos-from-the-browser): [Where the video plays](#where-the-video-plays) ·
  [Controls](#controls) · [Subtitles/CC](#subtitlescc) · [Switching](#switching) ·
  [If the display driver resets](#if-the-display-driver-resets) · [Tabs and windows](#tabs-and-windows) ·
  [Use my browser sign-in](#use-my-browser-sign-in) · [Limits](#limits)
- [Picture processing on other sites](#picture-processing-on-other-sites)
- [New versions](#new-versions)
- [Keyboard controls](#keyboard-controls): [Local Player](#local-player) · [Browser player](#browser-player) ·
  [In the browser, with the switch on](#in-the-browser-with-the-lux-acris-switch-on)
- Other pages: [Installing Lux Acris](user-guide/install.md) ·
  [Diagnostics and troubleshooting](user-guide/troubleshooting.md)

**By task**

| To | Read |
|---|---|
| Play your own files, a folder or a disc | [The Local Player](#the-local-player), [Discs](#discs), [Playlists and folders](#playlists-and-folders) |
| Play a web address, a stream or a site's page | [Web addresses and streams](#web-addresses-and-streams) |
| Watch YouTube from the browser in the desktop player | [From the browser](#from-the-browser-edge-chrome-or-firefox), [Videos from the browser](#videos-from-the-browser) |
| Change what the picture processing does | [The Post-processing rows](#the-post-processing-rows) |
| Keep picture settings for every video, or for one | [Presets](#presets), [Choices per video](#choices-per-video) |
| Set up HDR on an HDR display or TV | [HDR and tone mapping](#hdr-and-tone-mapping), [SDR video on an HDR display](#sdr-video-on-an-hdr-display) |
| Match the display's refresh rate to the video | [Refresh rate](#refresh-rate) |
| See what plays and what the player does to it | [The I overlay](#the-i-overlay-what-is-playing-and-how) |
| Set up subtitles | [Subtitles](#subtitles), [Subtitles/CC](#subtitlescc) in the browser |
| Send the sound to a receiver or TV | [Audio](#audio) |
| Take a screenshot | [Screenshots](#screenshots) |
| Save a video with the player's picture as a file | [Processed copy](#processed-copy) |
| Change a key | [Keyboard controls](#keyboard-controls) |
| Report a problem | [Save diagnostics](#save-diagnostics), [Diagnostics and troubleshooting](user-guide/troubleshooting.md) |
| Install, update or remove the players | [Installing Lux Acris](user-guide/install.md) |

## Before you start

### Web videos and yt-dlp

Both players open web videos from sites yt-dlp
supports through [yt-dlp](https://github.com/yt-dlp/yt-dlp), a separate
open-source program that Lux Acris does not include. Use your own copy (on
PATH, or `yt-dlp.exe` next to the player), or let the player download one when
you ask (local player: **Video ▸ Addresses ▸ yt-dlp ▸ Download yt-dlp…**;
browser player: **Browser setup**). Which copy runs is one setting for both
players: choose it in either place, which show the same page. Without one, web
pages do not open and the player says why; HLS and DASH streams, video files
on the web and your own files still play. Follow the terms of each site whose
videos you open.

### Discs

Blu-ray and DVD folders and `.iso` images play when they are not
encrypted. An encrypted Blu-ray (AACS, BD+) does not play. An encrypted DVD
(CSS) needs libdvdcss, a separate open-source library that Lux Acris does not
include: with your own 64-bit `libdvdcss-2.dll` in a folder on PATH the player
uses it. Without it, a DVD that opens and then stops says that it may need
libdvdcss. An encrypted DVD can also play with a broken picture and no message:
the player cannot tell it from a damaged one.

## Start playing

### The Local Player

- Start menu: **Lux Acris → Lux Acris**. The installer also adds it to
  Explorer's **Open with** menu and, unless you untick it, adds **Play with
  Lux Acris** to a folder's right-click menu (on Windows 11 under **Show more
  options**), which plays the folder.
  It opens the common video files, from MKV, MP4 and AVI to transport streams
  (`.ts`, `.m2ts`, `.tp`), Windows Media, RealMedia, DV and MXF.
- From a checkout: double-click **LuxAcris.cmd**, drop files or a folder on
  it (or on the open window), or run `.\run.ps1 --local 'C:\Videos\movie.mkv'`. A folder works too.
- The first time, the home page shows a short tour of five cards above
  Continue watching: **Next** and **Back** go through them, **Done** or
  **Hide the tour** puts it away for good (in a very low window it waits until
  the window is taller). This guide has everything it points to.
- In the window: **Open file… (Ctrl+O)** or **Open folder… (Ctrl+F)**, or drop
  a file, a folder or a playlist (`.m3u8`) on it. A file brings the other
  videos of its folder as the playlist. Drop a subtitle file on a playing video
  to add it.
- With nothing open, the home page has the buttons **Open file…**, **Open
  folder…** and **Open URL…**, then **Continue watching** (videos you have not
  finished) and, below it, **Watched**. When the next episode of a show you
  finished is found, the show moves up to Continue watching as that episode,
  marked "Next episode". Press Enter or double-click an entry to open it,
  Delete to remove it from the list: for 10 seconds **Undo** (Ctrl+Z) at the
  page's foot puts it back as it was (with the Playlist page open, Ctrl+Z
  first puts back what that page removed). Tab moves between the buttons and the
  list; a white ring shows where you are.
- Opening a file it has played before resumes where you stopped ("Resumed at
  1:02:03 · Home: start over"). Its audio and subtitle choices come back too.
- When the player is already running, opening more files hands them to that
  window.
- **The first start on a PC** (and after a new graphics card, graphics driver or
  mpv build, or on Direct3D 11 a Windows update to its compiler) shows
  **Preparing for this GPU**: the player compiles its picture
  options for this graphics card and measures what they cost (Fit to this GPU),
  with a progress bar, the current step and the time left. On the PC it was
  measured on this took about 20 seconds with Vulkan and a minute with
  Direct3D 11; a slower or busy PC takes longer.
  **Continue in the background** (or Esc) closes it at once; opening a video
  does too. What is left is then prepared while no video plays, and at the
  next start if needed; an option not prepared yet waits as before (see
  [Preparing a step for this GPU](#preparing-a-step-for-this-gpu)). An option that does not compile on this GPU stays off
  and its row says why. Started with a file (Open with, a drop on the
  shortcut), the player skips the screen and prepares in the background.

### Web addresses and streams

In the Local Player:

- **Open URL… (Ctrl+L)** plays a web address: an HLS (`.m3u8`) or DASH
  (`.mpd`) stream, a video file on the web, or a page of a site yt-dlp
  supports. Dropping a link on the window does the same. Streams get the full
  picture processing, with Auto's settings for streamed video, but are not
  added to Continue watching. Video with DRM (Netflix, Disney+, Crunchyroll
  and similar) cannot play.
- **Streams.** For an HLS or DASH address the player reads the stream's
  manifest first: **Video ▸ Addresses ▸ Quality** picks the variant up to
  that height (Best: the highest), and an HDR stream whose manifest says so
  (PQ, HLG or Dolby Vision) starts in HDR from its first frame. A live stream,
  or a page's live video, reads **Live** where the time would be, or how far
  behind live it is after a pause or a seek back; **Go to live** (End, or the
  right-click menu) goes back. The stream's own WebVTT subtitles are placed
  where the stream says (mpv alone shows them early); after a seek, the first
  cue may be missing and the lines can repeat, which is mpv's.
- **A page's playlist** (a playlist page of a site yt-dlp supports) plays in
  the window: its videos are listed at the top of the Playlist block under
  the page's own title for them, Next and Previous and Up next go through
  them (in a random order with Playlist ▸ Shuffle, around again with Playlist ▸
  Repeat ▸ The whole playlist),
  and a video that cannot open says why while the next one plays.
- **Video ▸ Addresses ▸ Request headers** sends headers of your own, such as
  Referer, with an HLS or DASH stream or a video file whose address is on
  the sites you list (never to pages: give yt-dlp `--add-headers` in Extra
  arguments). Once sent, they go to every server the stream points the
  player to: its playlists and segments on other hosts, and any address a
  server redirects to. They are saved as typed, so Cookie, Authorization and
  Proxy-Authorization are refused; the Playback log names them, never their
  values.
- **Video ▸ Addresses ▸ Recent addresses** (off by default) keeps the last 10
  addresses you open, offered in Open URL… and on its page. Privacy: they are
  kept in the player's settings on this PC without sign-in names, passwords
  and everything after `?` or `#`, so an address that needs them opens
  without them: such a row says **shortened, may not open**. A YouTube
  address keeps only its video, its playlist and the position in it (`v`,
  `list` and `index`), so it opens as it did the first time (a video in a
  playlist plays alone unless `--yes-playlist` is in Extra arguments); the rest
  (sharing and tracking codes, the start time) is left out. A video alone is
  kept as its `youtu.be` form. On some sites
  the path itself holds a sign-in token (signed CDN links), and that is kept.
  They are never in the Playback log or Save diagnostics.
  **Clear recent addresses** removes them; turning it off removes them too.
- **Pages (yt-dlp).** **Video ▸ Addresses** sets how pages open (streams and
  video files on the web open without yt-dlp, and local files never use it):
  - **Video ▸ Addresses ▸ Quality**: Best, 2160p, 1440p, 1080p or 720p, as in
    the browser player. A change reopens the video playing where it is (a live
    HLS or DASH stream at its newest part). A video file on the web has one
    quality, and where a stream's other quality cannot be opened the player
    says why.
  - **Video ▸ Addresses ▸ yt-dlp** says which yt-dlp runs, its version and where
    it comes from, and chooses it. **Automatic** (the default) uses the first
    it finds: the copy the player downloaded for you, a `yt-dlp.exe` next to the
    player, then the one on PATH (PATH's folders only, never the current
    folder). You can also choose one of these alone, or your own copy (Choose
    file…, a yt-dlp `.exe`). A copy that is not there is never replaced by
    another: pages then say yt-dlp is not installed. The choice is one setting
    for both players: the browser player runs the same copy, and its
    **Browser setup** shows this page.
    **Download yt-dlp…** (until the player has downloaded one) asks first, then
    fetches the latest yt-dlp from yt-dlp's official release on GitHub into your
    own `%LOCALAPPDATA%\LuxAcris\Updates`, never the install folder, and the next page
    uses it. **Check for updates** asks GitHub for the latest release; **Update**
    updates the copy the player downloaded. A download is used only when its
    checksums carry the signature of yt-dlp's release key and the file matches
    them; otherwise nothing changes, the current copy stays and the page says
    why. The player never updates or changes your own copy, the one next to it or
    the one on PATH. Some sites need a JavaScript runtime for yt-dlp: under
    **JavaScript runtime** the page shows the Deno yt-dlp finds (yours on PATH,
    or the one the player downloaded). With none, **Download Deno…** asks first,
    then fetches the Deno release this version of the player names from Deno's
    official release on GitHub into the same folder, and uses it only when the
    archive and `deno.exe` match the SHA-256 checksums the player pins (Deno
    publishes no signature). With the yt-dlp the player downloaded, the next
    page uses it; with another yt-dlp, your own yt-dlp config or a runtime
    chosen in Extra arguments, the player's next start does. A newer version
    of the player that
    names a newer Deno offers **Update Deno** for the copy it downloaded; your
    own Deno is never changed. Without a runtime, a page that needs one says
    so, and nothing stands in for it.
  - **Use my yt-dlp config and plugins** is off by default: yt-dlp then ignores
    your yt-dlp config files and plugins, so what the player gets does not
    depend on them. Turn it on to use them; a sign-in the player uses stays the
    only one, and yt-dlp never updates itself. It is one setting for both
    players: the browser player's own window has it too, under Browser sign-in.
  - **Extra arguments** passes yt-dlp options of your own, such as
    `--extractor-args "youtube:player_client=web"`. Options that run programs,
    write or read files, change what yt-dlp tells the player, or hold a password
    are refused, with the reason.
  - **Video ▸ Addresses ▸ Browser sign-in** (off by default) lets yt-dlp use a
    browser's sign-in for the sites you list under Sites…, for videos that need
    an account; it also applies to the videos of a listed site's playlist that
    are on that site.
    Privacy: yt-dlp then reads that browser's cookie store on this PC and sends
    a listed site its own cookies, so the site sees your account. For that video
    yt-dlp also sends the matching cookies to the sites the page redirects to or
    embeds (a video host, a player), which see your account there too.
    Addresses you open on other sites never use it; the player keeps and logs
    none. A browser that is open may lock its cookies: close it, or choose
    another. List each site itself (bbc.co.uk, not co.uk). It is one setting
    for both players: the browser player uses it for the addresses you open in
    its own window, where it is in the Video menu.
  - When a page cannot open, the message says why in a few words (the video is
    private, removed or not available in your country, the site wants you to
    sign in, the site is not supported, the network, yt-dlp too old or not
    installed); the Playback log has yt-dlp's own words.

### The browser player

- Double-click **LuxAcris-Browser.cmd**, or run `.\run.ps1 'https://www.youtube.com/watch?v=…'`.
- In the window, Ctrl+L opens the URL box, Ctrl+O opens a local file, and you
  can drop either on the window.

### From the browser (Edge, Chrome or Firefox)

1. Open a YouTube video and turn on the **Lux Acris** switch in YouTube's player
   controls.
2. The video plays in the desktop player. By default it sits inside the YouTube page
   (**Playback location → In the page**). Choose **Detached window** for a TV
   or a second monitor.
3. YouTube's own controls and keys now drive the desktop player. Its gear menu holds
   Audio, Subtitles/CC, Playback speed, Quality, Picture size, Screenshots, HDR output, Post-processing and
   Playback location. Likes, comments and recommendations stay on the page, and other
   videos you open in that tab follow.
4. Turn the switch off to return to the browser at the same position.

## The main screen

![The player with its console](user-guide/main-window.png)

The console along the bottom of the video has two rows: the seek bar between
the elapsed time and the length of the video, then the sound on the left, the
playback buttons in the middle and the window's tools on the right. On a
widescreen film it fits in the black bar below the picture.

| # | Control | What it does |
|---|---|---|
| 1 | Elapsed time | How far the video has played |
| 2 | Seek bar | Click or drag to seek; the mouse wheel over it seeks 10 seconds (up is forward). Chapters show as marks. Hovering shows a thumbnail or the time. |
| 3 | Duration | The length of the video |
| 4 | Mute | M. While muted it reads Unmute. |
| 5 | Volume | Click or drag anywhere on it, or Up / Down arrows. While audio goes to a TV or receiver as a bitstream, that device sets the volume. |
| 6, 8 | Previous / next file | In the playlist or folder (Shift+P / Shift+N); the tooltip names the file. Greyed where there is none ("No previous file"). |
| 7 | Play / pause | The large round button. Also Space or K, or a click on the video |
| 9 | Playback info | The [I overlay](#the-i-overlay-what-is-playing-and-how); underlined while it shows |
| 10 | Subtitles on/off | C; underlined while on. It only turns the subtitles on or off; the Subtitles button (12) opens their menu |
| 11–16 | Audio, Subtitles, Playlist, Video, HDR, Post-processing | Each opens its menu ([The menus](#the-menus)); underlined while it is open |
| 17 | Theater | T: maximise or restore the window; in full screen, to the maximised window |
| 18 | Full screen | F or F11, or double-click the video; Esc leaves it |

While a video plays, the console and the mouse pointer hide after 2.5 seconds
without mouse movement. Moving the mouse brings both back. A click on the
console never takes the keyboard away from the player: Space is always
play/pause. Messages from the player (what is being prepared, Compare, Up
next) appear at the top left of the picture, where no control covers them.

While the console shows, the subtitles move up above it, and they go back down
when it hides. In full screen the console and the settings menu are drawn
larger, so they read from across the room. In a window narrower than about
1070 pixels the Playback info button leaves the console (I and the right-click
menu still show the overlay), then, below about 990 pixels, the Processed copy
button (Ctrl+7 and the right-click menu still open it); a window filling half of
a 1920-pixel screen keeps the six playback menu buttons. Below about 910 pixels
they fold into one **Settings** button (three dots) that lists the menus. A wider window brings the buttons back.

**The mouse wheel** over the picture or the volume slider changes the volume, in
steps of 5 % as Up and Down do; tilting the wheel (or a horizontal wheel) seeks
10 seconds. Over the seek bar the wheel seeks 10 seconds, up forward. The
browser player does the same.

### The right-click menu

Right-click the video for Open file, Open folder, Open URL, Close file, Settings
(a submenu with the seven menus), Window size, Always on top, Playback info, Playback log, Save diagnostics, Keyboard
shortcuts, Add to playlist, Screenshot (with or without subtitles), Screenshots original
and processed, Open screenshot folder, A-B loop, Go to live (on a live stream), User guide and About.

The browser player's right-click menu has Open URL, Open file, Settings, Window size,
Always on top, Playback info, Advanced, Playback log, Browser setup, Screenshot (with or without
subtitles), Screenshots original and processed, Open screenshot folder, User guide and About.

### Screenshots

Screenshots are the picture as you see it, at the window's size, with every
Post-processing step (an SDR copy on an HDR display, and an HDR PNG on an SDR one, are at the
video's own size instead: below): Ctrl+S with subtitles, Ctrl+Shift+S without. Alt+S saves two
PNGs of the same frame, `… original.png` and `… processed.png`, to compare what
the processing does. They go to `Pictures\Lux Acris`, or the folder chosen under
**Video ▸ Screenshots**, which also sets JPEG or PNG. On an HDR display a
screenshot of HDR video is a 16-bit HDR PNG (a JPEG cannot hold HDR), or an SDR
copy at the video's own size if you choose that; SDR video is always saved as
an SDR copy there. HDR video on an SDR display is saved tone-mapped as you see it, or as
an HDR PNG at the video's own size if you choose that (a Dolby Vision profile 5 video as you see it). The message after a shot names the file and says when it
is HDR; a shot that fails says why.

The browser player takes screenshots the same way, with the same keys, in its own window and with the
Lux Acris switch on in YouTube's page (there of the picture in the page's player); a shot asked for while
no video plays says so. The format, HDR and folder choices are one setting for both players: a choice made in
one is the other's next shot. A shot is named after its video and the time in it: a YouTube video by its title,
a video from a private window (or one the player cannot tell is not private) as `Private video`, a file by its
name. The player saves each shot in the folder chosen and uploads none of them. On other sites the extension's
popup takes its shots of the picture the page shows ([Picture processing on other sites](#picture-processing-on-other-sites)).

### Processed copy

**Processed copy**, a menu of its own (the console's save button, Ctrl+7, or right-click → Settings), writes the
open video to a new file with the picture the player makes of it, every plugin you have on, so a TV or another
player can show that picture without Lux Acris. An HDR video becomes an HDR10 file, an SDR video an SDR file.
The file is Matroska (`.mkv`) with HEVC video and the sound and subtitle tracks you choose. The whole picture is
in it (Picture size does not apply), without Room or Dither. The picture is the one on your screen now: the
preset in effect, also one you chose by hand for this video, with the choices you changed for this video (the
processed picture also while Compare shows the original). Its edition, its sound offset and the subtitle delay
are the copy's too.

- **Size**: the video's own, or the largest picture of its shape that fits 1920 × 1080 or 3840 × 2160
  (the default).
- **Frame rate**: the video's own, or 50, 59.94 or 60 fps. At a set rate Motion works as on a display of
  that rate, with your Motion choice and its frame-rate limit; at the video's own rate it has nothing to add.
- **HDR peak**: the brightness the HDR10 file is made for, 1000 nits by default. Choose your TV's peak if
  you know it. Not used for an SDR video.
- **Encoder**: the encoder of a graphics card in your PC (fast; at first the one of the card the player runs
  on), or x265 on the processor (slower, smaller files). A graphics card's encoder that does not take a picture (some do not below a certain size)
  stops the copy and says which one, for which picture, and what to try; an AMD graphics card's says the sizes it
  takes.
- **Sound**: every sound track of the video, each **kept as it is**, written as **FLAC** (no loss),
  **Dolby Digital**, **Dolby Digital Plus**, **AAC** or **Opus**, or **left out**. Each format writes a track
  with each sound in its own speaker; where a format cannot hold the track's speakers as they are (Dolby Digital
  and Dolby Digital Plus hold 5.1 at most, Opus holds mono, 2.0, 3.0, quad, 5.1 and 7.1), it is written in the
  nearest layout the format holds, with silent speakers added where that is enough (2.1 as 5.1 in Opus audio) or mixed
  down where not, and its row says which (`5.1 from 2.1`). Every track
  is kept as it is unless you choose; a track that cannot be (a video whose edition joins parts of it, a format
  the file cannot hold) is FLAC, and says why. Under the formats, **Speaker layout** lets you write a track for
  other speakers: 7.1, 5.1 or stereo where the player itself plays the track that way when Audio ▸ Speaker layout
  is set to it (a 6.1 track as 7.1, a 2.1 track as 5.1), and mono. It is mixed as the player plays it on speakers
  of that layout (with Night mode off): each speaker the layout has keeps its sound. In stereo the centre and the
  surround speakers go into the left and right ones 3 dB quieter, a back centre 6 dB quieter; in 5.1 a track's
  side and back speakers share the surround pair, the side ones 3 dB quieter; in mono the left and right go in
  3 dB quieter, the centre as it is, the surround speakers 6 dB quieter. A layout with more speakers than the
  track leaves the others silent (a 6.1 track's back centre goes into both back speakers of 7.1, 3 dB quieter).
  The LFE, the low-frequency channel a subwoofer plays (the .1 of 5.1), is left out of stereo and mono, and the row
  says so (**Without the LFE**). The player reads a track's speakers when you open Sound or the track's page (it
  plays the track for a moment, in the background; until then Speaker layout shows **Reading…** and the formats
  **…**). A track whose speakers cannot be known can be written only by a format that holds all its channels
  (twelve channels of PCM: kept as they are, or left out). Your layout stays when you change the
  format, where the new format writes it; where it does not (Dolby Digital holds no 7.1), the track is written in
  that format's nearest layout and its row says which. A track kept as it is keeps its own speakers. The track playing now is the file's default sound track; each
  track keeps its own marks (commentary, for the hard of hearing). A sound file added to the video is left out.
- **Subtitles**: every subtitle track, each kept as it is, made **SRT** (text subtitles) or left out, and
  **In the picture**: one track drawn into the picture as you see it, with your size, position and text style
  (it can be kept as a track as well). While one is drawn, no subtitle track of the file is marked to show by
  itself, so another player does not show the drawn lines twice.

Your choices of tracks are for this video only. **Save a copy…** asks where to write the file and starts. The
copy first works out the picture as the player would show it (some seconds), then writes the picture, then each
sound track you chose in another format, then puts the file together; the page and its row in the menus show
which step and how far, and **Cancel** stops it and removes what it wrote. You can go on watching meanwhile; a
copy takes as long as your graphics card needs for every frame, which can be longer than the video. Until the
file is put together a copy needs about twice its size on that drive. The file gets its name only when it is
whole. A copy can be made of a video file on a drive, with the player's own mpv on Vulkan; where it cannot, the
row says why.

### The window

**Always on top** (Shift+T) keeps the player above other
windows, and is remembered. **Window size** makes the picture 50 % (Alt+0),
100 % (Alt+1) or 200 % (Alt+2) of the video's own size, or as large as the
screen allows; it leaves full screen first and never makes the window larger
than the screen. The browser player's own window and its detached window have it too; in the page, the
page's player sets the size. While a video plays, the display does not dim or sleep; paused,
Windows' own timer applies again. The title bars are dark.

### Save diagnostics

**Save diagnostics…** writes a text file to attach when you report a playback
problem: your Windows version, graphics card and driver, displays, the
decoder, what the player processes and how long each step takes on the
graphics card, dropped frames, your settings and recent warnings. It leaves
out file and folder names, web addresses and your user name; the file's first
lines say so. The home page's right-click menu has it too, beside Playback log.

When the picture stutters, the **Playback log** has a line for it with the time
in the video, for example "Player: 3 frames dropped at 1:06:12, after
example.exe came to the front". A full-screen picture can stutter for a moment
when another program's window comes to the front, even one you cannot see, and
again when the player is in front once more; the line then names that program
by its file name, and the player's log files keep the line as it is.
Save diagnostics says "another program" in its place.

### This guide and About

**User guide** (F1, or right-click the video or the
home page) shows this guide in the player, with its pictures and pages; web
links open in your browser. **Contents** goes back to the guide's contents,
and **Find in this page** (Ctrl+F) finds words in the page shown and counts
them: Enter or F3 goes to the next place, Shift+Enter or Shift+F3 to the
previous, and Esc clears the field. **About…** shows the version, the mpv
build, the licences of the player and of everything it includes, and how to get
the source code.

### Messages and errors

What the player says while a video plays appears on
the picture; while nothing plays it appears at the foot of the home page
instead (for example "Diagnostics saved" or "Scanning folder…"). When a video
cannot be opened, a red banner above the page says why, with **Show log** (the
Playback log), **Remove** and **Close**. Remove appears only when the file is in
Continue watching (or the viewing history) or the playlist, and takes it out of
both (its place and track choices are forgotten, as Remove from list does); it
says if a list could not be saved.

### The Playback log

The Playback log (right-click, or Show log on the banner) lists mpv's
warnings and errors and the player's own lines for this session, newest last,
with a line naming each file opened; a line that comes again right after itself
is shown once with its count (`(443 times)`). It updates while it is open, and follows the
end unless you scroll up; Esc closes it. **Copy** copies the lines and **Save…** writes them to a
text file. Both replace web addresses with `<url>` or, for an ordinary YouTube address,
`<youtube ID>`. Your user folder appears as `%USERPROFILE%` and file names stay.
**Open log folder** shows the player's log files, which are kept across sessions.
For a private tab, or when the extension cannot tell, the log shows `YouTube video <hidden>`.
Retrying the current private video from the Open box keeps its heading hidden, including when it fails to open.
An ordinary video's ID appears in the heading you can copy or save. The automatic log file can
name an ordinary video in a warning or a failure. The log still gives the playback
position, overlay placement, renderer events and known failure category. See [Privacy](../PRIVACY.md).

## The menus

![The Subtitles menu](user-guide/settings-menu.png)

Seven buttons on the console open the player's menus directly: Audio, Subtitles,
Playlist, Video, HDR, Post-processing and Processed copy. A menu opens as a sheet along the
right edge of the picture, from below the player's messages down to the
console; a long page scrolls inside it. While more rows lie below its edge, the
last rows fade out above a small arrow; at the end of the page the arrow goes.
Another menu's button switches to that menu; the open menu's button closes it.
Every row shows the value in effect; the arrow opens its page, which has the
row's name as its title. Use the mouse, or the arrow keys with Enter (Tab
works too); the row you move to always comes clear of the fading edge. Left or
Esc goes back one page, and closes the menu on its first page. A setting with a
few levels (Maximum volume, Peak brightness, Pause while the TV switches and the
like) is a slider on its page: Left and Right pick the next level at once, and
with the mouse the level under the handle shows until you let go. Right-click →
Settings opens any of them too, also on the home page.

| Menu | What is there |
|---|---|
| Audio | Track (the audio tracks), Night mode (Off, Light, Strong), Maximum volume (100 % to 200 %), ReplayGain (Off, Track, Album), Output device, Passthrough (HDMI) (a switch each for Dolby Digital (AC3), Dolby Digital Plus (E-AC3), DTS, DTS-HD MA / DTS:X and Dolby TrueHD / Atmos), Speaker layout, Encode to Dolby Digital, Exclusive mode, Audio delay, Keep receiver awake, Release when paused, Restart audio output |
| Subtitles | Track (Off and the subtitle tracks), Second subtitles, Size and position (with In black bars), Text style, Subtitle delay, Subtitle mode, Brightness in HDR, Load subtitles… |
| Playlist | The folder or playlist being played (see [Playlists and folders](#playlists-and-folders)) |
| Video | Playback speed (first, see below), Chapters, Edition (discs), Title (discs), Picture size (with Aspect ratio), Refresh rate (with Sync video to the display), Input range, Output range, Colour profile (ICC), Seek-bar thumbnails, Screenshots (format, HDR and folder), Addresses (Quality, Request headers, Recent addresses, yt-dlp, Browser sign-in, Use my yt-dlp config and plugins, Extra arguments), New versions |
| HDR | Output format, Tone mapping by, Tone curve, Peak brightness, Room, SDR video, Dolby Vision, Turn on Windows HDR for HDR video |
| Post-processing | The picture settings below |
| Processed copy | Size, Frame rate, HDR peak, Encoder, Sound (each sound track), Subtitles (each subtitle track, In the picture), Save a copy… (see [Processed copy](#processed-copy)) |

Audio's first line says what plays now, HDR's what the display gets. A track
you pick brings you back to its menu. The captions button, CC (C), only turns
the subtitles on or off; the Subtitles button beside it, with its own icon,
opens the Subtitles menu.

Playback speed sits at the top of the Video menu: minus, a slider, plus and
the speed itself, from 0.25× to 4× with pitch correction. The slider and the
buttons move in steps of 0.1 up to 2×, then 0.5 up to 4× (and 0.25 to 0.3 at
the bottom). For a speed between the steps, type it in the box, such as 1.35,
and press Enter; it is kept exactly, and minus or plus then go to the next
step down or up. With the keyboard, Up and Down reach the slider and the box;
Left and Right on the slider change the speed, Page Up and Page Down by five
steps, Home and End to the slowest and the fastest. Escape while typing in the
box puts the speed back; a second Escape closes the menu.

The YouTube player's own window has Audio, Subtitles/CC, Playback speed, Quality (the stream's
resolution), Video, HDR output and Post-processing in its gear menu. Its Playback speed is the control
above, with the same steps and keys; its Video menu has Chapters (YouTube's chapters, also marked on the
seek bar), Picture size, Refresh rate, Screenshots and Browser sign-in. Browser sign-in is the local player's
(**Video ▸ Addresses ▸ Browser sign-in**, see [Web addresses and streams](#web-addresses-and-streams)), with the
same choices and one setting for both players: while it is on, an address you open in this window on a site you
list, and each video of its playlist that is on a site you list, use that browser's sign-in, in place of the
sign-in a YouTube tab handed over; a video moved here from YouTube's page uses only that page's sign-in
([Use my browser sign-in](#use-my-browser-sign-in)), also after its browser closed. Each video decides as it
opens, a playlist's videos too, in either player, so a change in either player counts from the next one. When an
address you open here cannot use it, or its site wants you to sign in, YouTube's bot check included, the message
says so as in the local player. The Browser sign-in page also has the local player's Use my yt-dlp config and
plugins, one setting for both players: while it is off, yt-dlp reads no config files or plugins of yours here
either. A picture size is the video's own, kept while it plays
(another quality keeps it): each video starts at Fit, or at Auto crop where you chose it last in either player.
Auto crop looks only at a file on this PC: for a YouTube video its row is greyed and says why, the video starts
at Fit, and a Fit picked there leaves Auto crop the choice for your films. In the page, open
Post-processing ▸ Motion for the refresh-rate controls. Playback location lets you move the
picture into the detached window. Hover over the seek bar there to see the time. If that moment is in a chapter,
its title appears too. When YouTube has a thumbnail for that moment, it appears above the time.

## Picture settings

![The Post-processing page](user-guide/post-processing.png)

When you change an HDR or Post-processing choice, the other player uses it the next time it opens a video.
Each player still chooses what Auto runs for the video and display.
A choice marked “this video only” stays with that file unless you save it to a preset.
The first time you open either player after updating from 1.0.1, it brings the two players’ picture choices together.
Each preset keeps the changes you made while using it.
If the two players had different presets selected, the local player's preset stays selected. You can choose the other preset to use its changes.
A choice you changed in just one player carries over. If you changed the same choice in both players, the local player's choice stays. For this copy, Double from, Below 1× and From 1× count as one Rescale choice.
If you go back to 1.0.1, each player uses its original settings, and each file keeps its own Rescale choices. Updating again keeps your shared choices.

The Post-processing rows are listed in the order the steps run. A switch turns
a step on or off; the arrow (or Right) opens its choices. Turned off, a step
keeps its choice: Noise reduction, Artifact removal, Debanding, Motion and
Sharpening still tick it on their pages, which say that nothing runs, and turning the switch
on (or picking the ticked choice) brings it back. Off is off: nothing of that
step runs meanwhile (Motion's one exception: Even motion at faster speeds, below). **Auto** decides per
video, and the row says what it picked, for example "Auto · Deband detail". If a step cannot run, the row says so and why. The player never swaps in a
different method without saying so. Its own processing steps are the plugins:
Denoise, Restore, Deband, Chroma, Double, Upscale, Downscale, Motion, Sharpen and Dither.

For your own files the defaults change only what needs it: Artifact removal and Debanding
(Auto) remove what compression added, Sharpening's Auto sharpens streams, and a local file by the rule measured
for its kind (compressed files, at a strength that adds no more codec artifacts than streams get, and a high-quality SDR one enlarged about 2× where Double does not run), and Noise reduction, Expand to HDR and Wider colours (**HDR ▸ SDR video**) are
off until you turn them on. Motion starts on Auto. The Motion page says whether it uses Remove judder for this video and why. **Compare original** (B) shows the original picture at once.

### The Post-processing rows

A row with a switch says what runs for the video playing, or why it does not; a switch turned off shows nothing
beside it, and its page keeps your choice for when you turn it on. A choice that cannot be taken is greyed and
says why beside it; its tooltip says it in full.

| Setting | In one line |
|---|---|
| Deinterlacing | Auto removes combing from interlaced video (DVDs, 1080i Blu-rays) and leaves progressive video alone. A film whose frames are marked interlaced while its pictures are progressive (common on 1080i Blu-rays) is checked when it starts playing and left progressive: `Auto · progressive picture, not deinterlaced`. Film carried in 3:2 pulldown (local files from NTSC DVDs, some TV recordings and animation, up to 1920x1088) is checked the same way and shown at its own film rate (23.976 or 24 frames a second): `Auto · film frames restored`. |
| Noise reduction | Denoise reduces video noise and adapts to each video by itself (off by default). Two levels: Denoise · keeps grain takes out camera noise, keeps the character of film grain and leaves clean video nearly untouched; Denoise · removes grain takes out much of the film grain and heavy noise, and softens fine texture and moving detail. Temporal, a switch on the same page for either level (off by default), makes the picture steadier and a little cleaner, moving areas and scene cuts included, with small exceptions; it uses the next frame and adds no delay. It does not run with a Dolby Vision full enhancement layer (the row then says `temporal not with the enhancement layer`), nor on a GPU with too little video memory for it (`temporal needs more video memory`). Temporal is kept while Noise reduction is off and applies once Noise reduction is on. |
| Artifact removal | Restore cleans up blocking, ringing and mosquito noise in compressed video. Auto leaves good sources alone. |
| Debanding | Deband smooths banding in gradients such as skies and dark walls: Auto, Deband · compressed video, Deband · detail-preserving or mpv built-in. Auto picks a preset, or none, from the source's quality. |
| Rescale | Scales the picture to the window (on by default). Shrinking: Downscale. Enlarging up to 1.6×: Upscale. More than 1.6×: Double, a learned 2× doubler, then Downscale or Upscale for the rest of the way. The row names what runs now, for example "On · Double → Upscale"; where a step cannot run it says why, for example "On · Upscale (Double too slow on this GPU)". Colour detail is enlarged with Chroma · detail, which keeps more colour detail at edges; where it cannot run for a video, Spline36 does and the reason is shown. Off scales plainly, as Compare original shows it. The arrow beside the switch opens the Rescale pipeline: where Double starts (1.05× to 4×, or Off; in YouTube's page, steps from 1.2× to 3×, or Off), Downscale or mpv's Mitchell below 1×, Upscale or mpv's Lanczos from 1×, the chroma upscaler (Chroma · detail, the default, for a little more GPU time; Spline36; or Bilinear) and the Double model: Double Movie (the default; Fit to this GPU may put Double Max or Double Stream in its place, and says so), Double Stream, faster but less faithful (about 40 % less GPU time with Restore; on clean video it keeps less detail and flickers more), which cleans up compressed video's brightness detail while it doubles, at the strength Restore uses for the video, or Double Max (on graphics cards with matrix cores). A line says what runs for this video. A choice that cannot run with the others is greyed and says what it needs beside its name (Mitchell below 1×: needs Double from 2× or more, or off). Reset to defaults undoes it all. |
| Brightness and colour | Opens Brightness, Contrast and Saturation: three sliders for the picture as it is shown, HDR video included, at no change by default. Brightness lifts or lowers the whole picture, from −20 to +20 (each step a hundredth of white); Contrast spreads the tones away from mid-grey or brings them closer, from 50 % to 150 %, and leaves the colours as they are; Saturation gives less or more colour, from 0 % (black and white) to 200 %. The picture follows a slider while you drag it, and the setting is kept when you let go. They work in the video's own colours: on an HDR display SDR video changes as it does on an SDR display, relative to the SDR white, and raising Brightness or Contrast can make whites brighter than SDR white; an SDR display stops at white. The row names what is changed. The browser extension's popup on other sites has the same three with the same values; there the browser cuts off colours below black and above white before the extension sees them, so lowering Brightness or Contrast can bring detail above white into view in the players only. |
| Motion | Adds pictures between the video's frames when the display is faster than the video. A switch and a mode: Remove judder (every frame on screen for the same time, as 24 fps on a 60 Hz display; the film look stays), Partial (smoother, part of the way) or Smooth (fully smooth). In either player's own window, Motion starts on **Auto**: it turns Remove judder on by itself where the display has no mode at the video's frame rate or a whole multiple of it and shows the frames for uneven times (a 24 fps film on a display that offers only 60 Hz), and leaves Motion off elsewhere, without changing the display's mode; its switch is on and the row reads Auto and what runs; the Motion page says what Auto gives and why. Turning Motion off, or picking a mode, takes Auto's place, and picking Auto on the Motion page brings it back; the Local Player keeps the choice for that file ([Choices per video](#choices-per-video)), and for every video once saved to the preset. In the YouTube page, Auto uses the refresh rate of the display showing the video. At 60 Hz it turns Remove judder on for 24, 25 and 50 fps and leaves it off for 30 and 60 fps. At 120 Hz, 24 fps is already even. The page and the detached window share this setting. To keep a change in a preset, save the preset. A saved Off stays off. Picking a mode turns Motion on; turned off, it keeps the mode for when you turn it on again. Partial and Smooth have **Pictures per second**: steps that divide the display's rate, at least 1.5 times the video's (on 120 Hz, 24p gets 40, 60 or 120 fps); fewer take less of the GPU. Your choice is kept as a limit each video follows. In either player's own fullscreen window, Partial and Smooth run the display at its highest rate while they are on, and Remove judder at a whole multiple of the video's rate where it can (a line says so; the rate comes back when Motion is off). A mode that cannot help for the video is greyed, with the reason. When the GPU cannot keep up, Motion steps down to fewer pictures a second, then to Remove judder, then off. At a camera cut the old shot stays until the new one starts, with no picture made up between them, as without Motion, and repeated frames are held; it can miss a cut, and for 1.5 s after a start, a seek or a dropped frame it adds pictures between held drawings. Sound and subtitles follow one frame later. Where it has nothing to add (the display runs at the video's rate) the row says Not needed; where it cannot run it is off and says why. |
| Sharpening | Sharpen, adaptive sharpening at the screen's resolution: Low, Medium or High. Auto sharpens web video, and a local file by the rule measured for its kind (compressed files, at a strength that adds no more codec artifacts than streams get, and a high-quality SDR one enlarged about 2× where Double does not run). |
| Dithering | Reduces the picture to the display's bit depth without banding: Auto, Error diffusion (the Dither shader) or Blue noise. |
| Preset | The preset in effect, "· changed" while your choices differ from it; its page saves to or goes back to it, makes new presets, locks stages against Fit to this GPU, sets selection rules and the step-down ladder (see [Presets](#presets)). |
| Fit to this GPU | Auto (the default) gives up steps only when this GPU cannot keep up with the video, in the preset's order (as shipped, those that lose the least quality first) until the frame fits: error diffusion at 10 bits (blue noise dithers instead), Chroma (Spline36 enlarges the colour instead), Denoise's Temporal (where you turned it on), Restore's colour cleanup, all of Restore, Double Max (Double Movie doubles instead), Double Movie (Double Stream doubles instead, where Restore runs), Double (Upscale enlarges instead), Downscale (mpv's Mitchell shrinks instead; not on Vulkan, where it saves nothing measurable), and last Sharpen, then Deband (Fit tries mpv's built-in debanding at Mild or Balanced only on Vulkan for sources with up to 1920×1080 pixels); a large shortfall gives up Double and keeps Restore. Each step is shown in its row and in the I overlay, and, but for Sharpen's and Deband's, remembered for this GPU and driver, so the next video of the same kind starts with it. Where this GPU has room to spare, Auto also takes one step up: Double Max doubles in place of Double Movie (on graphics cards with matrix cores, on mains power with the energy saver off, not beside Motion's Smooth), the row says `Auto · 1 step up`, and Double Movie comes back when the room is gone. Keep my choices never gives anything up and takes no step up; if frames drop, the row says so. |
| Your shaders | mpv shaders of your own (.glsl, .hook files), in their own window: add, remove, order, switch on or off, and place each at Source (before scaling), Doubler · in place of Double (a shader that enlarges 2×; Double then stays off), After scaling or Output. A shader's parameters (its //!PARAM numbers) are set under the list: Apply values, or Reset to defaults for the file's own. Each new or changed shader, and each new value, is first checked on this GPU, unseen, at 1080p shown at 2160p (one that does not run there: at 2160p shown at 1080p), and stays off if it does not compile, is too slow for a 24 fps frame or takes too long to start; one that runs at neither size stays on, not measured; one that fails or stops the player is turned off and says why. The I overlay lists those that run, with the values you set. |
| Compare original (B) | Turns the processing off at once to compare the same frame (deinterlacing stays on). B again restores your settings. |

How each plugin works, what its Auto picks and what it costs:
[Denoise](plugins/denoise.md), [Restore](plugins/restore.md), [Deband](plugins/deband.md),
[Chroma](plugins/chroma.md), [Double](plugins/double.md), [Upscale](plugins/upscale.md),
[Downscale](plugins/downscale.md),
[Motion](plugins/motion.md), [Sharpen](plugins/sharpen.md) and [Dither](plugins/dither.md).

### Choices per video

Picture choices you change while a video plays are kept for that video: the
Post-processing rows, and the HDR and Video choices about the video itself (input
range, tone curve, SDR video, Dolby Vision), not the display's (output format, peak
brightness, output range, colour profile). They come back when it opens again, and
the next video starts from the preset in effect. While a video has its own choices, Post-processing and HDR start with
**This video's choices**, which lists them with their defaults (the preset's) and has **Save to
preset** (they become the preset's, for every video) and **Back to the preset**; the message when the video opens says
so too. The first time you change one during a video, its message ends with
"this video only". The choices belong to the file's place: a renamed or moved
file starts from the preset. A remembered choice this version no longer offers is not used: its default
runs, and the page says which. Videos from the web are not remembered.

### Presets

Your picture choices are a preset: **Defaults** is the preset every
player starts with. A change you make never changes a preset by itself.
Without a video (and always in the browser player) it is kept as a change of the preset
in effect: the **Preset** row, first in Post-processing, then reads for example
"Defaults · changed", and its page has **Save to preset** and **Back to preset**.
**Save as a new preset** keeps the current choices under a new name. On the Preset page,
**Never step down** locks a stage so Fit to this GPU never steps it down while that preset
is in effect (Motion steps first: fewer pictures a second, down to 36 fps; its own rule:
Remove judder, then off), **Selection rules**
choose a preset by the video's source and output (the first rule that holds wins), and
**Step-down ladder** sets the steps Fit to this GPU may take, their order, a condition on
each, the **Order** it runs them in and what it does when no step is enough. The conditions
a rule or a step can ask for: Source 576p or less, Source below 1080p, Source 2160p, HDR
source, SDR source, Video above 30 fps, Display twice the video rate or more, Shown at 2160p
or more, Shown below 2160p, HDR output, Streams, Vulkan and Direct3D 11. The ladder's
steps, as shipped: first Blue noise in place of error diffusion at 10 bits, then Denoise
without Temporal (where you turned Temporal on), Restore luma only, Restore off, Double Movie
in place of Double Max, Double Stream in place of Double Movie and Upscale in place of Double,
ranked by the quality each gives up. Then the candidate
steps, off until you turn them on: Bilinear in place of Spline36, Blue noise in place of
error diffusion (at 8 bits) and Denoise off; they are not ranked by themselves, because
none has a measured quality cost. Last come Sharpen off, then mpv built-in in place of
Deband: on as shipped, taken after every other step (in the default order).
A step taken says so on its row ("too slow on this GPU"). Where Noise reduction is why another stage
was given up, or why frames drop, its row says so ("costs Double on this GPU"), and a note says once how
much of each frame Denoise takes. **Import presets from a
file…** reads presets exported from the Fit to this GPU planning page. Both players share your chosen preset, Defaults, selection rules and step-down ladder.

### Preparing a step for this GPU

The YouTube player reuses picture options either player has prepared for this GPU. Options it still lacks are prepared as you turn them on, while the video plays or is paused; the rest of the preparation and the check of the GPU's matrix cores wait until no video is open in either player, paused or not. The local player prepares on its home page.
When you open a video, playback waits briefly for GPU preparation to stop. If preparation is still running, playback starts anyway and the Playback log tells you why.
When you return a video to YouTube, the hidden player stops preparing. The local player treats the page's video like video in any other program.
Fit to this GPU uses a saved reading for the same picture settings and size, or takes its first reading as the video plays.

The first time Denoise, Restore, Deband or Double runs on a GPU, its shader is compiled once. Where that
would stop the picture, it is prepared in the background instead and the step stays off
meanwhile: its row reads "Preparing for this GPU…" (or "Auto · preparing…"), and the picture
says "Preparing Restore for this GPU (one time) · it turns on when ready" and, when it is ready,
"Restore is ready and on". With
Vulkan this takes a few seconds; with Direct3D 11 (on PCs where Vulkan cannot start) from a few
seconds for Deband to between half a minute and a minute and a half for Double, longer while the
PC is busy. Later videos start with it at once.

## HDR, colour and the display

### HDR and tone mapping

The **HDR** menu (**HDR output** in the browser
player) shows what the display receives. It also sets the output format (Auto, HDR10, HDR · P3, SDR; Dolby
Vision output is listed but cannot be chosen, and says why), who tone-maps
(**HDR ▸ Tone mapping by**: the player or the display), the tone curve with dynamic peak detection and contrast
recovery, peak brightness, SDR video ([below](#sdr-video-on-an-hdr-display)) and, in the browser player, the
input/output range (the Local Player has them in its Video menu: **Video ▸ Input range** and
**Video ▸ Output range**). Both
players have the same page, and on YouTube the gear menu over the video has it
too. When Windows HDR is turned on or off while
the player runs (by [the switch below](#windows-hdr-for-hdr-video), in Settings or with Win+Alt+B), the picture follows within a
few seconds, without a restart: it goes black and the sound pauses for a moment while the output
is set up again. At the end of a video this waits until you seek back or the next video starts.

When the next file is a different kind of video (HDR after SDR, or the other
way round), the Local Player reads the file's own header first, so the first
frame already gets the settings for its kind. Discs and online videos have no
such header: there the first frames may still use the last video's settings.

### Dolby Vision without its metadata

Some remuxes keep the Dolby Vision label
but drop the Dolby Vision metadata (the RPU). Such a video plays as its base
layer, as HDR10 or SDR, and says so: the **HDR ▸ Dolby Vision** row reads
`Not used · no RPU in the stream (profile 8)` and the I overlay's input line
ends in `no RPU in the stream (base layer)`. For profile 9 (H.264) the player
cannot apply the metadata at all, and both say `RPU not supported for H.264`.
The same page's switches, **Apply Dolby Vision metadata** and **Enhancement
layer**, turn the metadata and a full enhancement layer off for a video that
looks wrong with them. Under **More of the metadata**, three more switches, on
by default, use the rest of it when the player tone-maps: **Scene offsets**, the
grade's corrections to each scene's brightness; **Trims for this display**, the
grade's own adjustments for displays near yours, blended for its peak; and
**Scene black, gamut and light levels**. Each says when a video has none of it.

### Measure scenes ahead

Measure scenes ahead (**HDR ▸ Tone curve**, on by default) is for HDR10
video without dynamic metadata: the player measures each scene a few seconds
before it shows, so the tone curve fits the whole scene from its first frame
instead of following each frame. It decodes the video a second time on the
GPU's video decoder and takes about half a GB of video memory at 4K. It needs
Dynamic peak detection and works for files on this PC only (not web videos);
it does not run for Dolby Vision and HDR10+ video, whose metadata already gives
each scene's brightness, or while the display tone-maps; its row says why.

### Colour profile

In the Local Player, on an SDR display, **Video ▸ Colour profile** applies a
display calibration profile (ICC): Auto (the profile Windows has for the
display, the default), a profile file you choose (.icc or .icm), or Off. With
Windows HDR on, or when Windows manages colour itself (automatic colour
management), Windows applies the display's calibration, so the row says the
setting is not used.

### Refresh rate

In the Local Player and the YouTube player's own window, **Video ▸ Refresh rate ▸ Match the display to the video** (on by
default) switches the display to the video's rate, or the nearest whole multiple where it has none,
while the video plays full screen, so no frame is held longer than another; the desktop rate comes back when you leave full screen, minimize the window, close
the file or quit. Returning YouTube to the page also restores the desktop rate. The page keeps that
rate because the browser sits under the picture, even in YouTube fullscreen. Its Motion menu shows
why Match is unavailable and lets you switch **Sync video to the display** on or off.
Choose **Playback location → Detached window** to use Match in full screen.
With the switch off the display keeps its own rate, unless a Motion mode is on
(Motion asks for the display's rate itself). Deinterlaced video counts at its field rate (1080i25 at 50);
**Video ▸ Refresh rate ▸ Pause while the TV switches** holds the picture while the TV changes mode.
**Even motion at faster speeds** (on by default): with Motion off or on Remove judder, when you speed up
a matched video past the display's rate (24p at 1.5× on 24 Hz), one picture a refresh is shown, every
frame used, instead of skipping frames; the Motion row then says `Every frame used`. Between 2 and 4 frames a refresh
(short of whole ratios) the movement is evened out, but some frames are still not shown (`Evened out, some frames not shown`). It
runs behind the picture's other settings, the defaults included, and for HDR video; where it cannot (a video
turned by 90°, settings that read too many frames ahead, a picture above 3840×2160 at over 2 frames a
refresh), the Motion row says `Frames skipped` and why, and frames are skipped as before. It works
while Match the display to the video is on: otherwise it is greyed, `Needs Match on`.
Many TVs also treat a 24 Hz signal as film and use their film picture settings for it (some offer
Filmmaker Mode only then), and handle 60 Hz and above like a PC's signal; this depends on the TV and
its settings. The display keeps its rate, and the page says why, when the video's rate is unknown or
variable, the display has no mode for it or refuses it. With Windows HDR on, the player checks HDR
2 seconds after a switch: if Windows turned HDR off at the new rate, the switch is undone, HDR comes
back, and that rate is not tried again until the player restarts or you change the Refresh rate choice.
If the refresh rate is changed outside the player (by another program or in Windows' settings) after the
player switched it, the player leaves the display at that rate and switches it no more, for Match or Motion,
until the player restarts or you change the Refresh rate choice; if the rate changes while nothing is
switched, the player switches to the video's rate again.

### Sync to the display

**Sync video to the display** (on by default) is under **Video ▸ Refresh rate** in either
player's own window and under **Post-processing ▸ Motion** in the YouTube page. It times each frame to the display's refresh and changes the
playback speed slightly, at most 1 %, with the sound resampled to match. Without it
the player keeps the picture with the sound by dropping a frame now and then, which
shows as a small jump, most of all when the display runs at the video's own rate
(Match the display to the video). It costs some GPU time on a fast display: the
last steps of the picture are drawn again at each refresh, so Fit to this GPU may
give up a little more there. It cannot run while the sound goes to a receiver as a bitstream (passthrough or
Dolby Digital encoding); the row then says so. While Motion has pictures to add, it syncs
to the display itself (the row reads "On · for Motion"); with a bitstream it times frames to the
display without changing the speed.

### Windows HDR for HDR video

**HDR ▸ Turn on Windows HDR for HDR video** (**HDR output ▸ Turn on Windows HDR for HDR video** in the
YouTube player and its menu in the page; on by default) turns Windows HDR on when an HDR video starts on a
display where it is off, and off again when an SDR video follows, when the video ends with nothing playing
next, or when you close the file or the player. A video that plays next (Up next, or the video YouTube plays
next) keeps it on until that video's own picture decides. Both players share this setting: a change in one
applies in the other from its next video. If the player closes unexpectedly,
HDR goes off once it has exited (the installed player) or at its next start. If Windows
restarted in between, the player leaves HDR as it is and says it may have been left on
(Settings ▸ Display ▸ Use HDR turns it off). Windows HDR you turned on yourself is
left on, and if you turn it off while a video plays, the player leaves it off for
that video. Many TVs show a black screen for a moment while they
switch; the picture follows once they have. Nothing turns HDR on again while or after the
player closes. When it cannot act, the row says why (for example "This display has no
HDR mode").

The YouTube player turns HDR on in its own window and while the video plays in the page, on the display
showing the page. Windows HDR applies to the whole display: while it is on, the browser around the video and
other apps look as Windows shows SDR apps in HDR (Settings ▸ Display ▸ HDR ▸ SDR content brightness). When
YouTube plays another video next (its countdown, or a playlist's next video, an ad first too), HDR stays on
until that video starts, and an SDR video turns it off. HDR goes off once YouTube shows that nothing follows:
the countdown cancelled, a YouTube page with no video, or YouTube unable to play the video or waiting for you in
the browser, as soon as YouTube shows it; its end screen with no countdown once the page has seen it twice (a
playlist shows it a moment before its next video): a second or two after it appears, or up to two minutes while
the YouTube tab has been out of view for some minutes (the browser then lets the page look about once a minute).
Once off at the end, HDR
stays off until the next video's own picture, or a seek back into the video, turns it on again. It also goes off
when the video returns to YouTube's own player. The YouTube player says that HDR may have been left on in its
own window; while it plays only in the page, the local player says it when it next starts.

### SDR video on an HDR display

When Windows HDR is on, both players convert SDR
video (most TV, web video, DVDs, standard Blu-rays) to HDR themselves. **HDR ▸ SDR video**
(**HDR output ▸ SDR video** in the browser player) chooses how:

| Choice | What you see |
|---|---|
| As SDR (default) | The SDR picture exactly: BT.709 colours, the BT.1886 (gamma 2.4) curve, white at the brightness Windows uses for SDR content (Settings ▸ Display ▸ HDR ▸ SDR content brightness). |
| Brighter SDR | The same picture with a brighter white: 160, 203, 250, 300 or 400 nits (White level). Everything scales with it; no highlights are added. |
| Expand to HDR | Inverse tone mapping: the brightest parts are stretched toward a peak (Expansion peak: the display's peak, or 400, 600, 1000 nits), while mid-tones stay close to SDR. It is an effect, not the original picture. It needs the Auto, Spline or BT.2446a tone curve; with another curve nothing is expanded and the page says why. |

The row and the I overlay say what is happening, read back from the
renderer, for example "SDR in HDR · white 160 nits (Windows) · BT.709 · no
expansion" or "SDR expanded to HDR · white 160 → 1000 nits · Spline · BT.709".
The I overlay, whose Output line gives the peak, says "white 160 nits → output".

Colours stay BT.709 in every choice. **Wider colours** (a switch under Colours on the same page,
off by default) stretches saturated colours toward the display's wider colours
while skin and other soft colours stay where they are. Pure red, for example,
moves most of the way to the display's own red. Like Expand to HDR, it
is an effect, not the original picture, and the status line then says "BT.709
widened (perceptual)".

HDR video is not affected. When the output is SDR (Windows HDR off), the
setting does nothing and says so.

## The I overlay: what is playing, and how

![The playback info overlay](user-guide/info-overlay.png)

Press **I** (or the ⓘ button) to show or hide it. It refreshes every second and
reads top to bottom, like the path the picture and sound take. It sits on a dark
box that fits its lines, so it reads over any picture, and its lines wrap shorter
in a narrow window:

- **File name.**
- **Input**: container, codec and profile, picture size (with the shown size
  when the pixels are not square, e.g. a DVD's 720×576 shown 1024×576), frame
  rate, bit depth and colour format, and hardware or software decoding. The
  second line is the source's dynamic range (SDR, HDR10, HDR10+, HLG, Dolby
  Vision with its base layer), its transfer and colour space, its range and
  its HDR metadata (the mastering peak and MaxCLL, for example "mastered at
  4000 nits · MaxCLL 1000 nits").
- **Processing**: one line per step that actually runs, in the order the
  picture goes through them, with the choice and the reason, for example
  "Chroma upscaling: 4:2:0 → 4:4:4 · Chroma" or "Upscaling: 1920×1080 → 2560×1440 ·
  Upscale" (where Upscale cannot run: "… · Lanczos · sigmoid"; sigmoid is named only when
  the player actually applies it: never to HDR video, and not to a plain bilinear
  enlargement). A step that
  is off is not listed; with Compare (B) the
  first line says "Compare: original picture, effects off". For HDR video the
  tone mapping step says who maps (the player or the display), the curve, what
  it is fitted to (the measured peak, HDR10+ or Dolby Vision scene data, or
  the static metadata) and the peaks, for example "Tone mapping: player · Auto
  · Spline · measured peak · 1000 → 203 nits". When a scene measured or
  described per scene is darker than the output's peak no peaks are shown:
  that scene needs no mapping, the next one may. On an HDR output the Output line below gives the output's peak, so
  this line says "output" instead of repeating it: "4000 nits → output", and
  for SDR video "white 203 nits → output". When the player cannot tell whether it
  maps (it could not read the GPU's steps for this frame) it says "mapping
  unknown". For Dolby Vision with its metadata applied, the tone mapping line
  names the curve and the Dolby Vision metadata, without peaks, and a line under it gives the current scene's peak
  from the Dolby Vision metadata and, when the player tone maps this scene,
  to what: "Scene peak: 550 nits · tone mapped to HDR 400
  nits" ("to SDR 203 nits" on an SDR output; "tone mapped 650 → HDR 400 nits"
  where the player maps from another peak than the scene's, as with Scene
  offsets); it changes with the scenes, also
  while paused or after a seek. With Trims for this display on, the line also
  names the trim in use and the title's metadata it comes from, for example
  "trim (1000-nit metadata on the 4000-nit master)", with the trim's own
  peak where nothing else gives it ("trim for 800 nits (600 and 1000-nit
  metadata)"). With Measure scenes ahead in use the tone mapping
  step says "measured ahead per scene".
  When the display does the tone mapping, only the scene's peak is shown.
  With Base layer chosen it is not shown. Just after a change, before the
  player has read this frame's steps, the tone mapping line says "mapping
  pending". When the
  source's colours are converted to the output's (BT.2020 to BT.709, for
  example) a Gamut line says how: "perceptual mapping", or "matrix only" for
  a plain conversion, with "colours outside BT.709 clip" when the source has
  colours the output cannot show.
- **Output**: the signal sent to the display (SDR or HDR, transfer, colour
  space, peak for HDR, bit depth, range). Below it, the display as Windows
  reports it and its refresh rate, with its peak where the Output line does
  not give it (an SDR output, or a peak you set yourself): the overlay says
  your display's peak once.
- **Renderer**: the GPU interface (Vulkan, Direct3D 11) and the decoder, with
  the reason if the player had to fall back. The players use Windows' own Vulkan
  loader; on a PC that has none they use their own copy and add "Vulkan loader:
  the player's own (Windows has none)". If Windows' loader is too old, the
  player does not start the video and asks you to update the graphics driver.
- **Frames**: frames dropped so far in this file (with how many the decoder
  dropped) and how long the graphics card takes to render one frame, for example
  "Frames: 0 dropped · GPU 4.21 ms per frame". With Sync to the display on it also
  counts frames shown late ("· 2 late"); mpv counts those only then. The time
  shows once enough frames have rendered since the last change, while playing.
- **mpv**: the mpv build that plays, "(installed)" (the picture above shortens the line). The players can take an mpv
  security update (a build tested for them, without a new installer), but this
  version has no address to get one from, so the line always reads
  "(installed)".
- **Audio**: the track, then whether it is decoded to PCM or sent as a
  bitstream, and to which output device ("TV or receiver decodes": the device
  behind that output decodes a bitstream). While a new track or output starts
  it says "Starting … output…" until it plays (at most 10 seconds). Then the
  audio delay, if any, and the current chapter.

## Playlists and folders

![The Playlist page of a series folder](user-guide/playlist.png)

- **Open folder…** (Ctrl+F, the home page or the right-click menu), or drop a
  folder: the folder and its subfolders become the playlist, in natural order.
- **Open file…** on a single video: the videos of its folder (without
  subfolders) become the playlist, in name order, so Next and Previous work.
  The video starts at once; the playlist fills as soon as the folder is listed.
- It starts where you are: the half-watched episode, or else the first unwatched
  one after the last you finished.
- **Playlist** mirrors the folder structure. The top page lists the
  folder's videos, then one row per subfolder ("Playing · 2/6" or "4 videos").
  A subfolder row opens that folder's page, and Left or Esc goes back up.
- **Playlist ▸ Add to playlist…** (Ctrl+Shift+O) adds files. **Playlist ▸ Clear playlist** empties it.
  In the list, the video playing has the play icon.
- On a video in the list, **Delete** removes it and **Alt+Up / Alt+Down** move
  it; right-click it for the same. After a removal, **Undo remove** under the
  list (or Ctrl+Z) puts the video back in its place, until the playlist changes
  again or the menu closes. A video that has gone since it was listed
  says "Not found". Removing the video that is playing keeps Next and Previous
  where it was in the list.
- **Playlist ▸ Shuffle** plays the playlist in a random order (the list keeps its own), a page's playlist too.
  **Playlist ▸ Repeat** plays this video again and again, or the whole playlist from the
  start after its last video.
- **Playlist ▸ Open playlist…** opens an `.m3u8` or `.m3u` playlist; **Playlist ▸ Save playlist…**
  saves the playlist as `.m3u8` (UTF-8, with paths relative to the playlist's
  folder where they can be). A playlist inside a playlist is read too; the
  message says what was left out (videos not found, web addresses, playlists
  listed twice or not readable). A saved HLS recording (an `.m3u8` beside its
  segments) opens as one video.
- At the end of a file, an **Up next** card on the picture names the next one and
  counts down 5 seconds before it plays (the card shows while the player is in front; the
  countdown runs either way). **Play now** (N) plays it at once, **Cancel**
  (Esc) stays on this one; closing the file cancels it too. Turn this off with **Playlist ▸ Play the
  next file automatically**. **Playlist ▸ Continue into the next season folder** decides
  whether it goes on into the next folder.
- Shift+N / Shift+P, the ⏮ ⏭ buttons and the keyboard's media keys move through
  the playlist.

## Subtitles and audio

The parts below are the Local Player's **Subtitles** and **Audio** menus. The browser player offers
the video's subtitle languages under **Subtitles/CC**, and its audio tracks under **Audio** (see
[The browser player window](#the-browser-player-window)).

### Subtitles

- **C** turns subtitles on and off (back on with the last track); **S** steps
  through the tracks, Off included. **Subtitles** also has a second
  subtitle track (Shift+S), size and position (= or + / -, Shift+Up / Shift+Down: Lower takes
  text subtitles down to their default place, image subtitles further, to the picture's edge; plain text
  subtitles sit at the bottom of the window, in its black bars where it has them, and **Subtitles ▸
  Size and position ▸ In black bars** puts styled subtitles there too and moves image subtitles down),
  delay (Z / X) and **Subtitles ▸ Subtitle mode** (Auto,
  Always, Forced only, Off). **Subtitles ▸ Load subtitles…** or a subtitle file dropped on the
  window adds one.
- **Subtitles ▸ Text style** sets the colour (white, yellow, light grey), the edge
  (outline, outline and shadow, or a box) and the outline's thickness of text
  subtitles, such as SRT. Styled subtitles (ASS, common in anime) keep their own
  look unless **Subtitles ▸ Text style ▸ Apply to styled subtitles (ASS)** is on;
  image subtitles, such as those on a Blu-ray, keep theirs.
- **Subtitles ▸ Brightness in HDR** sets how bright white text
  subtitles are in HDR video on an HDR display: 203 nits by default (the usual
  level of white in HDR), 100 to 300 nits, or the Windows SDR content
  brightness. Over SDR video, subtitles follow the video's white. Image
  subtitles, such as those on a Blu-ray, keep the brightness the disc gives them.

### Audio

- **Audio ▸ Maximum volume** lets the volume go above 100 %, up to
  200 %. Above 100 % the sound is amplified, and loud passages can distort.
  **Audio ▸ ReplayGain** evens out loudness between files that carry ReplayGain tags
  (Track: each file's own gain; Album: the album's). It cannot change sound
  that goes to a receiver as a bitstream.
- **A** steps through the audio tracks. The track you choose sets the
  preferred language for the next files.
- **Audio ▸ Passthrough (HDMI)** sends Dolby, DTS and their lossless formats to a
  receiver, and **Audio ▸ Encode to Dolby Digital** turns multichannel sound into
  Dolby Digital for a TV that mishandles it (stereo and mono stay PCM, and the row says
  so); both need **Audio ▸ Exclusive mode**, which they turn on themselves. Both are off
  by default. **Audio ▸ Speaker layout** is Windows speaker setup by default, or
  Everything the device accepts, Stereo, 5.1 surround or 7.1 surround.
- **Audio ▸ Night mode** (Off by default, Light, Strong) evens out loud and quiet passages
  for listening at low volume. Sound that goes to a receiver as a bitstream is left to the
  receiver's own night mode: the row then reads "By your receiver (bitstreaming)", and so does the
  message when you change the setting. If the video renderer does not take the night filter, the row
  reads "Not used · not taken" and the picture says "The video renderer did not take the night filter,
  so the sound plays as it is."; the Playback log has the renderer's own words. Audio also sets the delays
  (**Audio ▸ Audio delay**; Ctrl+= and Ctrl+- shift the audio by 10 ms). With
  **Video ▸ Refresh rate ▸ Sync video to the display** on (as it is by default), and while Motion runs, the player
  also delays the sound by the time each picture waits to be shown when it renders with
  Vulkan: 3 refreshes of the display, 125 ms at 24 Hz and 25 ms at 120 Hz. The delay page
  shows it on its own line; your own delay stays as you set it. Sync video to the display
  does not run while the sound is bitstreamed (Motion then times the frames itself); then, and
  with Sync off, the delay is added only where the pictures come at the display's rate (Motion
  running, or the display matched to the video).
  **Audio ▸ Keep receiver awake** keeps a silent signal flowing, also while paused,
  for a receiver or TV that drops the signal when the sound stops and then misses
  the first second, and **Audio ▸ Keep receiver awake ▸ Wait for the receiver** waits
  up to 2 s each time the device opens before the sound starts (with silence while Keep receiver
  awake is on), for one that misses the start; **Audio ▸ Release when paused** lets other apps play while the
  player holds the device in exclusive mode and is paused. The Audio line of the I overlay shows what actually
  happens.
- **Night mode**, **Maximum volume**, **Output device** and the output's **Audio delay** (kept for each device
  and sound format, System default as one device whichever one Windows uses; a file's own delay stays with the
  file) are one setting for the local player and the browser player: a change in one is used by the other from its
  next video. An output device that is not connected reads **Saved device (unavailable)**: the sound is not sent to
  another device in its place. If the chosen device does not open, the status reads **No output**; choosing a device,
  the same one again too, plays the track there once it opens. While a video plays, **Audio delay** is the delay of
  the device it plays on, also where the other player has chosen another device since: that device is used from the
  next video, or when you choose a device. With nothing playing, it is the delay of the device the next video opens
  on.

## The browser player window

Use the keyboard's media keys, the Windows media flyout or the lock screen to play
or pause the video, including when its picture is in the page. Next and Previous
go through a playlist you opened in this window, else use the connected YouTube page's controls. During a browser
ad, YouTube handles
the keys. A tab that handles Play and Pause keeps doing so on YouTube Home. If
you close the tab and keep the player window, the window handles Play and Pause.
When the tab handles the controls, its timeline and seek buttons move desktop
playback, and Stop pauses it. If a freshly reloaded tab cannot start its media
controls, the switch stays on and the player window handles the keys. If YouTube
already played with sound in that document, a blocked start returns playback to YouTube.

The media controls show the video title, or **Video** until a title is available.
For a private window's video the player sends only **Private video** as its title.
The player sends no channel name or video artwork.

- **Opening.** Paste a video URL (Ctrl+L), open a local file (Ctrl+O), or drop
  either on the window.
- **A playlist** you open in this window (a YouTube playlist's address,
  `https://www.youtube.com/playlist?list=…`, or a playlist page of another site
  yt-dlp supports) plays its videos in order, as in Lux Acris: **Playlist** on
  the gear menu's main page reads where you are (`2/5`) and lists the videos
  under the playlist's own title; a row plays its video. A YouTube video's
  address in a playlist (`watch?v=…&list=…`, or its share link `youtu.be/…?list=…`)
  plays that video, from the time the address gives or where you left it, then
  the playlist on from it, as YouTube does; a video handed over from YouTube's
  page is that video alone, and once you open something here that page's switch
  turns off and the page no longer controls the window. At the end of a
  video an **Up next** card counts down 5 seconds to the next one: **Play now**
  (N) plays it at once, **Cancel** (Esc) stays on this one; the last video stops
  at its end, unless **Repeat** plays it again (This video) or goes round the
  playlist again in play order (The whole playlist; with Shuffle, its shuffled
  order). **Playlist ▸ Shuffle**, **Repeat**
  and **Play the next file automatically** work as in Lux Acris and are
  remembered for this window, apart from the local player's. Shift+N / Shift+P,
  the ⏮ ⏭ buttons on the bar (shown while a playlist plays) and the media keys
  go to the next and previous video. A video that cannot open says why in its
  row while the next one plays. Each video has its own qualities, audio tracks
  and chapters, and a quality change reloads the video playing where it is.
  Privacy: yt-dlp lists the playlist once and opens each video as it plays, as
  for any address you open here, with the sign-in you turned on for a video
  handed over from an ordinary YouTube window (a private window's ends when you
  open something here), or, for a video on a site **Video ▸ Browser sign-in**
  lists while it is on, with that browser's sign-in instead; the player keeps no list of the
  playlist and saves a position only for the video its address names.
- **Always on top** (Shift+T, or right-click) keeps this window above other windows, as in
  Lux Acris, and is remembered for this window apart from the local player's. While the video
  plays in the page it keeps the browser's place among the windows instead; back in this window,
  Always on top is as you set it.
- **Quality** is the source stream's resolution, not the output size: the
  scaler always fills the window. Only the resolutions the video offers are
  listed, named as YouTube names them (a vertical 1080p video is 1080p). Auto
  plays the best stream and shows what is playing, for example
  "Auto · 1080p". **1080p Premium** appears as its own choice when the formats
  the player received include YouTube's enhanced-bitrate stream (see
  [Use my browser sign-in](#use-my-browser-sign-in)). A choice reloads
  the stream at the same time, keeping pause and speed, and is remembered as a
  ceiling for later videos. Local files keep their own resolution.
- **Audio** first says what plays now (**Now:** the track, codec, channels and rate),
  then **Track** lists the video's audio tracks as YouTube names them (a language,
  *original* for the original sound, *descriptive* for a described one), each with its
  codec, channels and bitrate, the one playing checked. Choosing one, or pressing **A**,
  switches the sound once the player has fetched the new track: the picture, the time
  and the quality go on. A video you open in the player starts on the track YouTube
  marks as its default; a video moved from the page starts on the track the page's
  player was playing (during an ad too), and moving it back sets the page to the track
  you were hearing before the page goes on from the player's time. If the page's
  player does not take that track, the message under the video says which track the
  page plays, where the extension can read the page's player. When the track asked
  for a video (the page's, or one you picked, at a reload) is not offered to the
  player, **Audio** says so and names the track that plays. A video with one track shows that track; a live
  video's sound comes with its picture, and **Track** shows what plays.
  Below Track, **Night mode**, **Maximum volume**, **Output device** and **Audio delay** are the local
  player's, with the same choices and one setting for both players ([Audio](#audio)). This player always
  plays the sound as PCM, so Night mode is never left to a receiver (the row says when the video renderer does not
  take its filter), and Audio delay is the output device's delay for PCM: Ctrl+= (or Ctrl++) and Ctrl+- shift it
  by 10 ms in this window (in the page they stay the browser's zoom); a YouTube video has no delay of its own. In
  YouTube's page its gear menu names no output device, since the page can read that menu: it offers System
  default, and you choose another device in the extension's menu (its button in the browser's toolbar), which the
  page cannot read, in this window or in the local player. While the video plays in the page, YouTube's volume
  slider and mute button set the sound, up to 100 %, and Maximum volume does nothing there and says so. Moving the
  video into the page keeps the volume and mute you last set, in the page or in this window, a volume above 100 %
  coming down to 100 %; YouTube's slider shows the nearest of its own levels at or above it (0 while muted, as
  YouTube's slider always does), and its mute button shows the mute. Its mute button changes the mute alone. YouTube's
  own volume and mute, with any change you make on its slider or mute button in the page, come back whenever
  YouTube's own player plays: the switch turned off, an ad or the next video before it moves to this window, the
  page reloaded or left.
- **Subtitles/CC** lists the video's caption tracks, manual and automatic, and
  Off. **Load subtitles…** adds an SRT, ASS or VTT file. **Size and position** makes
  the captions larger or smaller (= or + / -) and higher or lower (Shift+Up / Shift+Down),
  as in Lux Acris; Lower takes them down to their default place, no further. YouTube's
  captions sit at the bottom of the window, in its black bars where it has them, and **In
  black bars** puts a loaded ASS file there too. The size and position stay for every video
  and the next time the player starts; they are this player's own, apart from Lux Acris's.
  When you turn the switch on, the player takes the caption size you chose in YouTube's
  caption options (Font size) since it last opened a video from this browser profile, where
  YouTube saved that choice after you last set the size here; YouTube's Reset counts as
  choosing 100 %, each time you press it. A colour or another option changed there brings
  no size, except where the player has no size read there to compare: the first time,
  after a video opened while YouTube kept no caption options of yours, or after the
  extension is added again; YouTube's size then comes with any change YouTube saved after
  you set the size here. Choosing there again the size the player last read there is not
  seen: set the size here instead. Where YouTube keeps no caption options of yours (a
  private window, after clearing the site's data), the player keeps its own size.
  YouTube's 300 % and 400 % give the player's largest, 200 %.
  **Subtitle delay** (Z / X)
  moves the captions in 100 ms or 1 s steps, as in Lux Acris: a positive delay shows
  them later. It lasts until the player closes. **Second subtitles** (Shift+S) shows a
  second language at the top, as in Lux Acris; another video starts without it. **Text
  style** sets the captions' colour, edge and outline, and **Brightness in HDR** how
  bright white captions are in HDR video, both as in Lux Acris ([Subtitles](#subtitles)); the text style is this
  player's own, Brightness in HDR one setting for both players. YouTube's own caption
  colours and fonts are not carried over.
  When you turn the switch on, the video starts with the captions YouTube showed, whatever
  the subtitle mode: on, in the language and kind YouTube showed (its language, region or
  script, and its automatic captions if YouTube showed those), or off. The videos that follow it
  (YouTube's next video, a playlist) keep the captions you last chose, on YouTube or here,
  in that language and script, a video's own captions before its automatic ones. Where a
  video has no such captions here, they stay off and the player says so; YouTube's
  translations of its automatic captions are offered, translations of a video's own
  captions are not. **Subtitle mode** (Auto, Always, Forced only, Off, as in Lux Acris)
  decides from the next video once you pick one, and for a video you open in this window:
  with Auto, a video whose sound is in neither your language nor English starts with
  subtitles in your language, else in English; your language is that of your YouTube
  interface for the videos a switch brings, else Windows'. Its row says what started the
  video (`as on YouTube`, `kept your choice`; under Off only `as on YouTube`). **C** and the
  captions button turn on the video's last captions, else those you chose, else the first
  language Subtitles/CC offers.
- **Playback info** (I, the ⓘ button left of the captions button, or right-click)
  shows the overlay described in [The I overlay](#the-i-overlay-what-is-playing-and-how):
  the video's title, then Input (YouTube for a stream), Processing, Output,
  Renderer and Audio (the track, codec, channels and rate). There is
  no display line under Output: this window does not control the display.
- **Advanced…** (right-click, or the last row of the gear menu's main page) holds only what
  the gear menu does not: the threshold and grain of mpv's built-in deband (its
  strength in the gear menu sets both; these fine-tune them), the stats line and
  the Playback log button. Your own mpv shaders are in Post-processing ▸ Your shaders,
  as in the local player. Every other setting is in the gear
  menu.
- Hover over the video information to see the decoder in use.
- Resolution, speed, volume and picture settings are kept between sessions. When you stop a YouTube video at
  least 30 seconds in, the player keeps its ID and position in `%LOCALAPPDATA%\LuxAcris\Local\library.youtube.sqlite`.
  It forgets the position in the last 5% of the video, or in the final minute if the video is longer
  than two minutes. When it uses a saved stop, **Resumed at** shows the time and **Home** starts over.
  A timestamp pasted into **Open video** opens at that time. Live streams have no saved position.
  InPrivate, incognito and other private windows skip saving and resuming. So does a connection that cannot
  tell whether the window is private, including an older extension. To forget the positions, right-click the
  local player's home page and choose **Clear viewing history…**. A YouTube video still playing when you
  clear history saves its current position the next time the player saves.

## Videos from the browser

With the **Lux Acris** switch on, YouTube's page stays as it is (navigation,
recommendations, likes, comments) and the video plays in the desktop player.
No account credentials are copied, unless you turn on the sign-in below.
In InPrivate, incognito and Firefox's private windows the switch shows only once you allow the
extension there ([Add the browser extension](user-guide/install.md#add-the-browser-extension)).

The desktop player opens the video through yt-dlp, which is not included (see
[Web videos and yt-dlp](#web-videos-and-yt-dlp)). **Browser setup**'s yt-dlp card
is the local player's **Video ▸ Addresses ▸ yt-dlp** page (see
[Web addresses and streams](#web-addresses-and-streams)): it shows which copy
plays the videos, or why none does, and chooses it (one
setting for both players; a chosen copy that is not there is never replaced,
and a video then says why). **Download yt-dlp…**, **Check for updates**,
**Update**, **Remove downloaded yt-dlp…** and Deno's rows work as there: each
runs only when you press it; **Download yt-dlp…**, **Download Deno…** and the
removals ask first, while **Update** and **Update Deno** start at once, for a
copy the player downloaded when you asked. **Use updates**, shown once the
player has downloaded yt-dlp or Deno, checks weekly for a new yt-dlp release,
and downloads the newer Deno an update of the player names, for the copies the
player downloaded only; both players check while they run. Follow the terms of each site whose videos you
open.

### Where the video plays

**Playback location → In the page** (the default)
puts the video over the page's player. It follows scrolling, resizing, browser
zoom and YouTube's full screen, and other windows cover it as they would cover
the browser. The whole picture fits above a dark strip that holds YouTube's
controls, so neither the picture nor captions are cropped. In full screen the
strip hides after 2.5 seconds without input. The video hides while its tab is in
the background or the browser window is minimized, and in Firefox while its own
interface has the focus, such as the address bar (Firefox draws its suggestions over
the page), the find bar or the sidebar: click the page to bring it back. The
browser's menus open above it. If the picture finds no place over the page's player
for 3 seconds, the video moves to the **Detached window** and the page says so; if
contact with the tab is lost, playback returns to YouTube. Where In the page cannot
run, the switch plays the video in a **Detached window** at once and the page says
why: in a browser whose window the player does not follow (it follows Edge, Chrome and
Firefox), in Firefox with a desktop player from before In the page came to Firefox
(update the player), and in Firefox with its fingerprinting protection on
(`privacy.resistFingerprinting`), which hides where the page is on the screen (a page
first opened in full screen cannot tell: there the video moves after 3 seconds). The
gear and the extension's popup then show In the page greyed with the reason.
**Detached window** shows the normal browser player window
without reloading the stream or changing its position, speed, processing or
pause state; choose **In the page** again to reattach. The choice lasts for the
browser session, and the extension's popup sets the default.

### Controls

YouTube's video stays paused while the desktop player plays. When a recording
finishes, the page plays its last moment silently and out of view. YouTube sees
the video end and decides what follows. Your YouTube volume and mute stay as you set them.
YouTube's play/pause, seek bar, mute, volume and keys drive
the player, and its gear menu holds Audio, Subtitles/CC, Playback speed,
Quality, Picture size, Screenshots, HDR output, Post-processing and Playback location. Playback speed
is the player's slider, with its steps from 0.25× to 4×; a speed between the steps is typed in the player's
window, and shows here as a step of its own. YouTube's < and > still step its own speeds. Picture size has the
player's sizes, Zoom and Aspect ratio, for the video playing. Screenshots takes the player's three shots (with
subtitles, without, original and processed); their format and folder are set in the player's window. Once the desktop
player opens the video, the play button, a click on the picture with the menu
closed, Space or K can play or pause it before the time appears. With the gear
open, the arrows and Escape navigate the menu, Space and Enter activate a focused
button, and K still plays or pauses. During the switch, opening the gear or pressing
play shows a waiting message over the picture. If the player asks you to try again,
the message clears when a press or a status update confirms the video has opened.
The time and the seek bar run
with the player; other changes show on the next status update, about a second
later. While you hold the seek bar, its thumb and the time follow the pointer, and the player seeks once,
where you let go; outside full screen, Esc lets go without a seek (in YouTube's full screen the browser takes
Esc first, to leave full screen). The seek bar shows thumbnails when YouTube has
them, and chapters with their titles; the chapter title beside the time opens
a chapter list. The ⓘ button left of the captions button shows the player's
Playback info over the picture, underlined while it shows. Timestamp links in the description and comments seek the
player and keep the pause state and speed. Full screen (its button,
double-click or F) is YouTube's own while the video sits in the page, and the
player's own when detached; YouTube's theater control still changes the page
layout. Audio and Post-processing have the same rows as the player's own gear menu, the Preset pages included
(Rename… and Import presets from a file… only in the player), with the same values and tooltips but for three on
Audio ([the player's window](#the-browser-player-window), Audio): the output device's name stays out of the page,
Maximum volume does nothing there and says why, and the delay page names no keys. The Rescale pipeline, a window in the player, opens as pages of this menu. Compare, or turning effects off, does not reproduce YouTube's own
renderer pixel for pixel. With the switch off, YouTube's own settings menu is
unchanged.

### Subtitles/CC

**Subtitles/CC** lists Off, the original audio language, English and your
YouTube interface or account language, without duplicates; a language the
video has no subtitles in is left out, and a video with none says, once it
has loaded, "No subtitles for this video". **More languages** has the rest. Below
them, **Second subtitles**, **Size and position**, **Text style**, **Subtitle delay**
and **Subtitle mode** open the player's own pages, and **Brightness in HDR** is a slider
(the same rows as in the window); Shift+S steps through the second subtitles. When you turn the switch on, the player takes the caption size
set in YouTube's own caption options as [the player's window](#the-browser-player-window)
says under Subtitles/CC; YouTube's other caption options, such as colour and font, stay
YouTube's. C turns subtitles on or off, closing this menu; it opens this menu only when there is nothing to
turn on.

### Switching

Turning the switch on takes the page's pause state, speed, volume and mute. The desktop player
uses whichever is later, the page's current time or its saved stop. Opening a timestamp link directly
or from outside YouTube, following a timestamp in YouTube's text in the same tab, or seeking on the
page chooses the time for this visit. A video title or thumbnail uses the ordinary start rule.
Reloading the tab while the desktop player is playing lets it carry on where it is. Switching on after the
video ends replays it from the beginning. **Resumed at** appears when the saved stop takes you further
ahead. **Home** always starts the video over.
A return to the page still in progress keeps its position. An ad's time is ignored. A video that follows keeps
the desktop player's sound settings. If you mute or unmute during a YouTube ad, that choice carries
into the video. Turning the switch off pauses the desktop player and hands the position, speed and pause
state back to the browser: YouTube's player resumes as it is, and once it shows the video
itself again, the video moves to the desktop player's position. If
the desktop player closes or its connection fails, YouTube resumes from the
last position the player confirmed, which can be about a second old; turn the
switch on again to reconnect. While the desktop player closes, the page says
"The desktop player is closed" at once rather than that it is busy, and turning
the switch on starts it again. If
YouTube's video does not come back within 10 seconds (after any ad), or it
stays at that time for 10 seconds while playing, or fails, the page reloads at
that time, once (a paused video stays paused there); turning the switch on
meanwhile takes that time and speed, playing or paused as it was, during an ad
too. A
live stream goes on where the page held it. A
handoff that fails restores the browser's
previous play state and shows the error. Switching back while the
player is still opening the video cancels that load.
When the desktop player cannot play the video (YouTube does not give it the video, or its
renderer stopped or is not running), the video stays with YouTube's player or goes back to it as
above, and the message over the picture says why after **Error:**, with **Show log**, which opens
the player's Playback log, and **Close**. It stays until you close it, turn the switch on again or
YouTube opens another video; the page's other messages go after 5 seconds, also when YouTube opens
another video.

### If the display driver resets

When Windows resets the graphics driver (the
screen goes black for a moment), or the player's video renderer stops, the
player starts a new renderer and continues the same video at the same
place with the same settings. The video, the player's status line and the page
say that it happened and at what time; the frames in between are not shown. If
it happens again within 10 minutes, playback returns to YouTube with the
reason instead, because a graphics card that keeps resetting can freeze the PC:
close other programs that use the graphics card. Turning the switch on again
works once 10 minutes have passed since the restart (before that, the page says
how long is left). A video handed back to YouTube (the switch off) is not
reloaded in the player after a reset.

### Tabs and windows

One tab controls the player at a time; another tab can
take over. Closing the controlling tab stops playback in the page; a detached
window plays on. Browsing YouTube's home page or search leaves the current
video playing until you choose another.

With the switch on, the next video plays in the same place. In a playlist,
YouTube follows its order, including Shuffle and Loop. Each video starts at the later
of its own time on the page and its saved stop. Outside a playlist,
turn YouTube's **Autoplay** on to play its Up next video, or off to stop on the
last picture. While the tab is in view, choose **Cancel** if YouTube shows a
countdown, or press Replay to watch again. Switching off during the countdown
leaves it running on the page. A background tab can go straight to the next video.
If YouTube plays an ad first, it plays in the browser at YouTube's volume.
Use YouTube's mute button or press M in the tab to mute the video and any ads that follow.
The desktop player takes the video when the ad finishes. In a detached
window, as on the page, a message tells you when YouTube is playing an ad or waiting for you in the browser, cannot
play the video there, or waits for you to open the YouTube tab.
If playback stops early, the player stays on that video.
A video opened directly in the desktop player stops at its end; a playlist opened there goes on to its next
video (see [The browser player window](#the-browser-player-window)).

Back and forward in the browser reconnect the tab without another switch. With several player windows
open, the extension drives the first one that took the browser connection.
When the player starts it
stays on its screen and keeps full screen; browsing does not take the focus.
The connection is your own: the player serves it for your Windows account in
your session only, and nothing (your sign-in included) goes to a connection held
by another account, another session or a sandboxed (low-integrity) program; the
page then says so, and a player that cannot serve the connection says why at the
top of its window (a Note when another of its windows has it). Another program
that runs as you outside a sandbox is not told apart: it already has your access
to your files and browser profile.

### Use my browser sign-in

The desktop player fetches streams without your YouTube account, and the
quality list shows the formats it received: **1080p Premium** can appear
with the sign-in off. Turn on **Quality → Use my browser sign-in** to use your
account: the video reloads with the browser's sign-in, and the quality list
shows the streams your account may play.

- Sign-in is off by default. Edge and Chrome remember a separate choice for private windows.
  In private Firefox windows the switch stays off because the player saves sign-in data to a temporary file.
  You can use browser sign-in in an ordinary Firefox window.
- It needs the extension's access to cookies, which is not part of the
  install: allow **Browser sign-in** in the extension's toolbar menu first.
  Without access, an unsigned video shows **Permission needed**. Turning **Browser sign-in**
  off there clears the ordinary and private window choices and ends the sign-in in the desktop
  player, with no tab needed; so does taking the access back anywhere the browser offers it.
  Turning sign-in off in every kind of window that had it on gives the access back.
- Only that tab's youtube.com cookies are shared, only with the desktop
  player on this PC, and fresh with each video. They are kept in a file in your
  Windows temporary folder for yt-dlp. The player keeps one browser sign-in at a time, the one that
  came with the last video a browser handed to it. For a video from an ordinary window, the player stops
  using the file and tries to delete it when you turn the sign-in off, when another video handed to it
  brings another sign-in or none, or when it closes. Closing the tab does not end it, nor does closing
  the browser while the player's own window plays on, and until then the videos you open in the player's
  own window use it too, except those on a site **Video ▸ Browser sign-in** lists while it is on, which use
  that browser's sign-in instead. For a video from a private
  window, it also does so when its tab closes or leaves YouTube, when the switch takes the video back,
  when you open something in the player's own window, when the extension is updated, turned off or
  removed, and when the browser closes. A video that used the
  sign-in and is still playing reloads without it. With a desktop player of the same version as the
  extension, turning the sign-in off in one browser (or browser profile, or kind of window) ends only that
  one's. Cookies are never logged.
- Removing or turning off the extension does not end an ordinary window's sign-in: the desktop player
  keeps it until another video is handed to it or it closes. Turn the sign-in off first.
- The switch shows whether the desktop player last reported using this browser's sign-in. While the
  page waits for an answer to your click, the row says **Waiting…**. If sign-in fails, the row shows the reason. Hover over the
  row for the full message. For **No account cookies received**, sign in on youtube.com and
  check that the extension has access to youtube.com. **Still in use** means the desktop player has
  not stopped using your sign-in yet: turn the switch off again or close the desktop player. While the
  player is too busy to answer, the extension also asks it again by itself.

### Limits

The desktop player's picture covers the video in the page. During desktop
playback YouTube's own video stays paused. At the end the page plays its last
moment, so YouTube can record the video as watched. The
extension adds no reactions or comments, imports no browser cookies except
with the sign-in above, and does not promise access to age-restricted or
private videos. The installer offers a Firefox connection on Windows, and In the page works there too, with the
differences COMPATIBILITY.md lists. For the signed add-on and its availability, see [Install](user-guide/install.md#firefox)
([COMPATIBILITY.md](../COMPATIBILITY.md#firefox-on-windows)).

## Picture processing on other sites

On sites other than YouTube the extension can process the picture in the page
itself. Open the extension's popup on a page with a video and turn on
**Picture processing**. The browser asks once for access to that site; the
switch stays on for the site until you turn it off or remove the access.
On a newly enabled site, **Artifact removal**, **Debanding** and **Sharpening**
start on **Auto**, **Rescale** starts on **On** and **Noise reduction** starts off, as in the
players. The rows show **Auto · Restore detail**,
**Auto · Deband compressed** and **Auto · Medium**. Sites already on keep all
their choices, including stages left off.

You can change each setting for the site.

- **Noise reduction**: Denoise, with the players' two levels, **Denoise · keeps grain** and
  **Denoise · removes grain**. How much colour noise it takes out depends on how the browser
  hands the video to the page. In tests with Chrome and Edge on one PC, H.264 video always came
  with its colour already smoothed by the browser, and Denoise took out much less colour noise
  than the players. On 2026-12-06, VP9 and AV1 video came as decoded with the browser's hardware
  decoding on, and on the VP9 test videos Denoise took out as much as the players; with it off,
  their colour came smoothed too. On 2026-12-16, in Chrome and Edge 159, every test video came
  with its colour smoothed, VP9 and AV1 included, with hardware decoding on or off. The site's
  player may name the format in its statistics (H.264 as avc1, VP9 as vp09, AV1 as av01), and the
  browser's page `chrome://gpu` (`edge://gpu` in Edge) lists under Video Acceleration Information
  the formats the graphics card decodes. Temporal does not run on other sites: it reads the next
  frame, and the page has only the frame on screen. Choose it in the desktop player or for
  YouTube.
- **Artifact removal**: Restore. The page cannot read a video's bitrate, so **Auto** goes by its size,
  as the players answer usual web video of that size: it restores video up to 1080p, wider 1080-line
  video and 1920×1200 included, and leaves video of 2560×1440 and more (1440p, 4K) alone, usually a
  high quality source. The choice then reads **Auto · off**. Chosen by hand, Restore runs on 1440p
  and 4K video too, where the graphics card keeps up.
- **Debanding**: Deband, the same as in the desktop player.
- **Rescale** uses Upscale when the picture grows and Downscale when it shrinks. Above 1.6× on both axes,
  Double runs first when its complete chain fits this GPU. The row shows the chain, such as **On · Double → Downscale**,
  and gives the reason when a step is off.
- **Sharpening** offers Auto, Off, Low, Medium and High. Sharpen runs on the picture
  at the size it is shown, as it does on an ordinary (SDR) screen in the player.
- **Brightness**, **Contrast**, **Saturation** and **Expand limited range**. The first three are the
  desktop players' (Post-processing ▸ Brightness and colour): the same value gives the same picture as the
  players show on an SDR or an HDR display, except that the browser cuts off colours below black and above
  white before the extension sees them. Where the players send the display HLG, their three are off and say so.
- **Fit to this GPU**: **Auto** or **Keep my choices**, as in the desktop players (below).

To see what the processing changes, turn on **Compare original**. You see the
page's own video. Turn Compare off to bring back the processed picture, even
while paused. Your choices, GPU timings and site access stay in place. Rows
that would run keep their chosen values and say **Held while Compare original
is on**. Compare stays on for the next video on the same page. Changing a
picture setting or turning Compare off in the popup shows the result for that
site's players in this tab. Other tabs keep their own view. Leaving the page
ends its comparison. Turning off **Picture processing** ends it across the site.

Press **B** while the video is in view. **Original** or **Processed** appears
briefly by the video. If processing stays off, the message says why. B works
when the page itself has keyboard focus, when the video or the player framing
it has focus, or when the focused control sits entirely over the video, such
as a seek bar. For an embedded player, click the video first. While the player
handles B, the site's B shortcut is inactive. Text fields, lists and controls
the extension cannot identify keep the key. If focus is on a control below the
video or elsewhere on the page, or the video is out of view, use **Compare
original** in the popup. For a player from another site, select its site there.

Under each row the popup says whether it is on. The extension times what you chose on your
graphics card. When you resize the player, the processed picture keeps playing while the
extension checks whether the new size needs another timing. **Fit to this GPU** decides what
happens when the card cannot keep up with the video's frame rate, as in the desktop players.
**Auto** gives up what the players' Fit to this GPU gives up first, until the rest keeps up:
Restore's colour cleanup (Artifact removal then reads **On · luma only for this GPU**), then all of
Restore, then Double (Upscale enlarges instead), then Downscale (the browser shrinks the picture
instead), then Sharpening, then Debanding; where giving up Double is enough, Restore keeps running.
Brightness, Contrast, Saturation and Expand limited range, then Upscale, then Noise reduction go
only after all of those. A stage given up says "too slow on this GPU" with the time it took, and
the Fit to this GPU row says how many steps were taken, such as **Auto · 2 steps down**. While
the extension changes to a lighter choice, the page shows its own picture. **Keep my choices** runs what
you chose and gives nothing up: where the card cannot keep up, frames drop, and the row says
**Keep my choices · frames drop**. In both, a stage the card cannot run says why, such as not
enough GPU memory. A new graphics card or browser version is timed again, a
stage that was too slow or failed is timed again the next day, and **Time
again** in the popup times everything again at once.

**Playback info**, after the picture settings in the popup, says what the players' Playback info (I) says where the
page knows it, in their order, and follows the page while the popup is open: the video's size, its own frame rate
and its pixel format (Input); Fit to this GPU with the time the graphics card takes per frame for the picture drawn,
against the time between frames at the playback speed, and the size it was timed at where that is another size
(`timed at 3840×2160`), or under Compare original "Compare: original picture, effects off"; then, while the
processed picture is shown or held, its depth (Output) and the graphics card (Renderer). A browser without its
developer features names the card by its maker and family only, for example `amd rdna-4`. The players' other lines
are about their window, the display, the decoder and the sound, which the page does not have.

**Screenshot without subtitles** takes the picture the page shows: the processed one, or under Compare original the
page's own. **Screenshots original and processed** takes both, from one frame. Each is a PNG file that the popup
hands to the browser's downloads, named as the players name theirs: the video's title as the site gives it to the
media controls, else the page's title, then the time in the video, and `… original.png` and `… processed.png` for
the pair. The browser puts the files where it puts downloads, or asks where if it is set to. Where a file of that
name is there already, the browser numbers the new one, each file of a pair on its own (`… original (1).png` beside
`… processed.png`). The processed picture is the one the page shows. The original is the page's own picture of the
same frame at the same size, as Compare original shows it; where the page scales the video, its sharp edges can
differ slightly from what the browser shows. A filter the site puts on the video (one that greys it, say) is in
neither picture. A shot holds the picture alone: subtitles and controls drawn over the video are not in it, so the
players' Screenshot, with subtitles, is not here. The buttons are greyed while no processed picture is shown or held,
and are off in private windows: the browser would list the files among the downloads of its normal windows.

Some videos cannot be processed. Nothing is drawn over them, and the popup
says why: protected (DRM) video, which covers the big streaming services; a
video the site loads from another address without allowing it to be read;
HDR video; a browser without WebGPU; a video with non-square pixels; and a
site that puts the video element alone in full screen. Processing also stays
off while it would cover the browser's own video controls, while the site
turns, skews or mirrors the video, and while the video plays in
picture-in-picture.

Subtitles Chrome or Edge shows for a video, such as a site's subtitle track you
turned on, are drawn over the processed picture where the browser places them,
in your caption style from Windows (Settings ▸ Accessibility ▸ Captions), which
the extension reads through the browser connection. To know where and how the
browser draws them, the extension reads the site's subtitle file again, and a
style sheet from another site that the page cannot read, from the address the
browser loaded it from, without cookies, once the browser has loaded it and only
where it would draw the subtitles; it reads another site's sheet with nothing of
the page or of the extension in its request (see [Privacy](../PRIVACY.md)). Where it cannot draw them as the browser
does, processing stays off while the subtitles are on, and the popup says why:
**Off · the browser's subtitles would be covered** when it has no reading of the
caption style (without the desktop player's browser connection), **Off · reading
the site's subtitles** while a subtitle shows before that file or sheet is read,
**Off · the site's subtitle style cannot be matched** when the site or its
subtitle file styles them, **Off · the site's subtitle style cannot be read**
when a style sheet or the subtitle file cannot be read again (such as another
site's sheet that only that site or the page may read, or a file behind a
redirect), and **Off · the subtitles'
placement cannot be matched** for subtitles in a region or a subtitle the
site's file does not hold as the page shows it.

A video inside an embedded player from another site follows that site: it is
processed only where picture processing is on for the player's site, with that
site's settings. On such a page the popup lists the page's own site
(`· this page`) and the sites of the large frames from other sites in it
(`· embedded`), the largest first. To process the player's video, choose its
site in the list, turn on **Picture processing** and allow access to that site:
the video is processed, and the rows change it. Until you choose, the popup
first shows the site of a video you are comparing, then one with a processed picture.
If neither is available, it shows the site of a video it found or the page's own site. It
does not list a player inside a frame from a site that is off, and lists a
player whose frame went on from its first address to another site under that
first site, which does not reach it. Allowing turns the site on in that tab,
also if the browser closes the popup while it asks.

Turning **Picture processing** off also gives back the access it asked for that site (not
while another site of the same host, on another port, is on, nor access you
gave the extension for all sites in the browser). Turning it off forgets the site's
settings. Turning it on again starts with the choices for a new site.

## New versions

Once a day the installed players ask GitHub for the latest release. When a newer version is out,
a note says so while nothing plays (on the local player's home page, or in the browser player's
window): **Download** opens the release page in your browser, and **Close** hides the note until
the next version. Nothing is downloaded or installed for you: install the new version yourself.
Turn it off with **Tell me about new versions**, in the local player under **Video ▸ New versions**,
in **Browser setup ▸ More options** or in the extension's menu (its button in the browser's toolbar):
one setting for both players. GitHub sees your IP address and the player's version, nothing else
([PRIVACY.md](../PRIVACY.md)).

In the browser, the extension's menu has the local player's **New versions** page: the last check,
the switch, and **Download** while a newer version is out. While a video from YouTube is in the
desktop player, the note over the video says `A new version is out.` with **Download** and **Close**
whenever that video is not playing: while it opens (once `Opening video in the desktop player…` has
had its few seconds), paused or at its end; never while it plays or YouTube plays an ad. It stays
until you close it or it no longer applies (the switch turned off, the new version installed).
**Close** there or on a player's notice keeps that version, and any older one, quiet in both
players; the menu still shows it. In Edge and Chrome the browser runs the extension's old code until
you reload it: the menu says when the extension is older than its folder or the player, and so does
that note ([Update](user-guide/install.md#update)). The menu and the note read what the players last
found on your PC; they ask nothing online themselves.

## Keyboard controls

### Local Player

Change any key with **right-click → Keyboard shortcuts…**. The keys marked
*fixed* cannot be changed. The keys work whenever the player window is active,
wherever the mouse is. While a menu is open, it keeps the arrows, Enter,
Space, Esc and Tab for itself.

| Key | Action |
|---|---|
| **Playback** | |
| Space, K | Play / pause |
| Left / Right | Back / forward 5 s |
| J / L | Back / forward 10 s |
| Ctrl+Left / Ctrl+Right | Back / forward 1 min |
| Home | Start over |
| End | Go to live (while a live stream plays) |
| 0 … 9 | Jump to 0 %, 10 % … 90 % (fixed) |
| PgUp / PgDown | Previous / next chapter |
| , / . | Previous / next frame |
| N | Play Up next now (during the countdown) |
| Shift+L | A-B loop: set A, set B, clear |
| E | Next edition (on a Blu-ray: next title) |
| [ / ] | Slower / faster (0.25× to 4×, the speed slider's steps) |
| Backspace | Normal speed |
| Media keys | Play, pause, play/pause (fixed) |
| **Audio** | |
| Up / Down | Volume up / down |
| M | Mute |
| A | Next audio track |
| Ctrl+= (or Ctrl++) / Ctrl+- | Audio delay +10 ms / −10 ms |
| **Subtitles** | |
| C | Subtitles on / off |
| S | Next subtitle track |
| Shift+S | Next second subtitles |
| Z / X | Subtitle delay −100 ms / +100 ms |
| = (or +) / - | Subtitles larger / smaller |
| Shift+Up / Shift+Down | Subtitles higher / lower |
| **Picture** | |
| B | Compare with the original |
| W | Next picture size (Fit, Fill, Crop 2.39:1, Crop 1.85:1, Auto crop: the black bars the file itself has, looked for once per file, only in a file on this PC: on a stream, a disc or a network drive W passes it and its row is greyed; once chosen, the next files start at it until Fit is chosen on one) |
| Ctrl+S | Screenshot |
| Ctrl+Shift+S | Screenshot without subtitles |
| Alt+S | Screenshots original and processed |
| **Files** | |
| Ctrl+O | Open file |
| Ctrl+F | Open folder |
| Ctrl+L | Open URL |
| Ctrl+Shift+O | Add to playlist |
| Ctrl+W | Close file |
| Ctrl+Z | Undo remove (the home page's list, the Playlist) |
| Shift+P / Shift+N | Previous / next file |
| Media previous / next | Previous / next file (fixed) |
| **Window** | |
| F, F11 | Full screen |
| T | Theater (maximise / restore) |
| I | Playback info |
| Ctrl+1 … Ctrl+7 | Open or close the Audio, Subtitles, Playlist, Video, HDR, Post-processing or Processed copy menu |
| Shift+T | Always on top |
| Alt+0 / Alt+1 / Alt+2 | Window size 50 % / 100 % / 200 % |
| F1 | User guide |
| Esc | Cancel Up next, then leave full screen (fixed) |

Keyboard shortcuts, Shuffle, Repeat and Window size: fit the screen have no key
until you give them one. Digits and symbols work with or without Shift, and with
AltGr where your layout needs it (`[` and `]` are AltGr+8 and AltGr+9 on German
keyboards); Ctrl with a symbol key is the symbol that key types on your layout (Ctrl + the
main + key on a German keyboard is Ctrl++, Ctrl + - on Swiss and Nordic keyboards is Ctrl+-).
On the home page only Open file, Open folder, Open URL,
Close file, Full screen, Add to playlist, the menu keys, Always on top,
Keyboard shortcuts, the User guide and Audio delay (the next file's device) act. The arrows, Enter, Delete, Home, End, PgUp and PgDown stay with the list there.

### Browser player

The Local Player's default keys, for everything this window has, with the same
messages on the picture. These keys cannot be changed here.

| Key | Action |
|---|---|
| **Playback** | |
| Space, K | Play / pause |
| Media keys | Play, pause, play/pause (fixed) |
| Previous track key / Next track key | Previous / next video: of a playlist opened in this window, else the connected YouTube page's |
| Left / Right | Back / forward 5 s |
| J / L | Back / forward 10 s |
| Ctrl+Left / Ctrl+Right | Back / forward 1 min |
| Home | Start over |
| 0 … 9 | Jump to 0 %, 10 % … 90 % |
| PgUp / PgDown | Previous / next chapter (the video's YouTube chapters) |
| , / . | Previous / next frame |
| [ / ] | Slower / faster (the speed control's steps, 0.25×-4×) |
| Backspace | Normal speed |
| N | Play Up next now (during the countdown) |
| Shift+P / Shift+N | Previous / next video: of a playlist opened in this window, else the connected YouTube page's |
| **Audio** | |
| Up / Down | Volume up / down |
| M | Mute |
| A | Next audio track |
| Ctrl+= (or Ctrl++) / Ctrl+- | Audio delay +10 ms / −10 ms |
| **Subtitles** | |
| C | Subtitles on / off |
| S | Next subtitle track |
| Shift+S | Next second subtitles |
| Z / X | Subtitle delay −100 ms / +100 ms |
| = (or +) / - | Subtitles larger / smaller |
| Shift+Up / Shift+Down | Subtitles higher / lower |
| **Picture** | |
| B | Compare with the original |
| Ctrl+S | Screenshot |
| Ctrl+Shift+S | Screenshot without subtitles |
| Alt+S | Screenshots original and processed |
| W | Next picture size |
| **Window** | |
| F, F11 | Full screen |
| T | Theater (maximise / restore) |
| I | Playback info |
| Shift+T | Always on top |
| Alt+0 / Alt+1 / Alt+2 | Window size 50 % / 100 % / 200 % |
| Esc | Cancel Up next, then leave full screen |
| Ctrl+L | Open a URL |
| Ctrl+O | Open a local file |

### In the browser, with the Lux Acris switch on

The browser player's keys above, except Always on top and the window sizes, which are the window's own,
Ctrl+= and Ctrl+-, which zoom the page, and where YouTube's own keys stay in charge.
PgUp / PgDown, the frame steps (, and .), [ / ], Backspace, Home, A, C, S, Shift+S, Z, X, B, W, = (or +), -,
Shift+Up / Shift+Down and the screenshot keys show the same messages on the picture as in the player's window, and so
do YouTube's own Up / Down, M and < / > for the volume, the mute and the speed they leave, also at the end of a range
(`Volume 79 %`, `Sound on`, `Speed 1.25×`; the volume on the player's own scale, where YouTube's half volume is 79 %).
A volume, mute or speed set with a click or a drag on YouTube's controls shows no message, as a click or a drag on the
player's own slider and buttons shows none.
While the switch is on, Ctrl+S and Ctrl+Shift+S take a screenshot in the page instead of the browser's own use
of them; Edge keeps Ctrl+Shift+S for its own web capture, so there the shot without subtitles is in the gear's
Screenshots. The keys typed with AltGr ([ and ] on German and other layouts) work as typed. The other keys show their
change in the controls under the video, without a message on the picture; play / pause, the seeks and the jumps show
none in the player's window either:

| Key | Action |
|---|---|
| Space, K | Play / pause |
| Left / Right | Back / forward 5 s |
| J / L | Back / forward 10 s |
| Ctrl+Left / Ctrl+Right | Back / forward 1 min |
| 0 … 9 | Jump to 0 %, 10 % … 90 % |
| Home / End | Start over / end (with the focus in the player) |
| PgUp / PgDown | Previous / next chapter |
| , / . | Previous / next frame |
| < / > | Slower / faster (YouTube's own speeds) |
| [ / ] | Slower / faster (the player's steps, 0.25×-4×) |
| Backspace | Normal speed |
| Up / Down | Volume (YouTube's own keys; the desktop player follows the YouTube volume) |
| M | Mute |
| A | Next audio track |
| C | Subtitles on / off (`No subtitles` when the video has none) |
| S | Next subtitle track |
| Shift+S | Next second subtitles |
| Z / X | Subtitle delay −100 ms / +100 ms |
| = (or +) / - | Subtitles larger / smaller |
| Shift+Up / Shift+Down | Subtitles higher / lower |
| B | Compare with the original |
| W | Next picture size |
| Ctrl+S / Ctrl+Shift+S | Screenshot / without subtitles |
| Alt+S | Screenshots original and processed |
| I | Playback info |
| F, Esc | Full screen, leave full screen (YouTube's own full screen while the video sits in the page) |
| T | YouTube's theater mode |

The keys follow their position on the keyboard, so they also work with a
Cyrillic or other non-Latin layout. Typing in YouTube's search or comment
fields is never taken as a key. After you click a control, Space still plays
and pauses; it does not turn the Lux Acris switch off. On the switch reached
with Tab, Space and Enter turn it, once for a held key.
