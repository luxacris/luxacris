# Changelog

## 1.2.0 (2026-12-19)

Seeking in both players follows your newest input and stops when it does, YouTube's page seeks once where you let go
of its seek bar, and the picture processing takes less GPU time.

**Both players**

- Seeking follows your newest input. Left / Right, J / L, Ctrl+Left / Right, Home, the number keys, the chapter keys
  and list, the wheel, the −10 s / +10 s buttons, the seek bar and the A-B loop move one target: the clock and the
  seek bar show it at once, and a step adds to it (ten presses of Right: 50 s on). While you hold a key, the picture
  keeps up with key frames near the target; when you let go, at most one more seek follows, to the exact time. On an
  RX 9070 XT (19 December 2026, Vulkan and Direct3D 11), on files whose key frames are about 1 s apart, a 2 s hold
  of Right stood at its target 0.06-0.13 s after the release, and ten presses 100 ms apart 0.06-0.14 s after the
  last; a file whose key frames are far apart, or a slow stream, takes longer. Before, each press waited behind the
  one before it.
- A click or a drag on the seek bar moves the handle and the time with the pointer, and the player seeks once, where
  you let go.
- Frame steps (, and .) run in the order pressed, between seeks too. A step that cannot run says why on the picture:
  `No video`, `Still picture` (such as a cover picture) or `End of video`.
- A stream whose server cannot seek seeks within what the player has loaded; a seek outside it leaves the clock where
  it is and says `This stream can only seek within what it has loaded`, once.
- A paused video counts as playing: preparing for this GPU and the check of its matrix cores wait while a video is
  open in either player, paused or not, so Play after a pause no longer waits for them (before, a pause in the
  YouTube player started them, and its Play waited for them to stop). An option you turn on is prepared at once,
  beside the video. A YouTube video left open, paused or at its end, holds off the local player's preparation on its
  home page; the Playback log says the preparation waits for another player window.

**Lux Acris, the player for your own files**

- The chapter keys (PgUp / PgDown) step from where you are going; past the last chapter they go to the end.
- Go to live (End) says `Live point not known yet` while the stream's live point is not known.

**Lux Acris for the browser**

YouTube's page:

- The seek bar seeks once, where you let go: while you hold it, its thumb and the time follow the pointer; outside
  full screen, Esc lets go without a seek. Before, each move sent a seek, and the bar went back to the player's time
  between them.
- Left / Right, J / L, Ctrl+Left / Right and the media keys' back and forward reach the desktop player as steps that
  it adds to where you are going, as its own keys do: Home and then Right lands at 0:05, also before the page has
  heard where Home went. The page's clock and seek bar show where you are going.
- The picture over the page is kept through full screen: back at a size the page had, it takes its place there at
  once. In Edge and Chrome, while the page's report of a new size is on its way (going full screen, a resize), the
  picture stays where it is for half a second at most, where it hid until the report before; in Firefox, going full
  screen still hides it until the report.
- After the extension's folder is updated and the browser restarted, Edge and Chrome can keep running the
  extension's earlier background with its new pages. The note over the video then says `This extension is older
  than the version in its folder: click Reload on its card in the browser's extensions page, then refresh YouTube.`
  instead of `Unknown extension request.`, and no longer comes back every second.

Other sites:

- Upscale and Downscale take less GPU time and give the desktop player's picture on the same frames; 1.1.0's
  Upscale differed from it where only the width was enlarged. Denoise takes less GPU time, and Deband a little less
  at 720p and 1080p.
- Denoise now also runs on graphics cards for which the browser offers only WebGPU's least work-group memory;
  Downscale now needs more than that, and on such a card it is `Off · the GPU could not run it`.
- In tests with Chrome and Edge 159 on one PC, every video came with its colour already smoothed by the browser,
  VP9 and AV1 included, with hardware decoding on or off, so Denoise there takes out much less colour noise than in
  the desktop players.

**Picture processing**

- Less GPU time: Sharpen, Chroma, Motion, Deband (both presets), Upscale (most at 1.5× and 2× on Vulkan), Downscale,
  Denoise (both levels, with and without Temporal), Dither's error diffusion, blue noise, and Room. On a Radeon
  RX 9070 XT at 3840 × 2160, error diffusion ran 2.717 to 3.804 times as fast at 8 and 10 bits; in tests through
  13 December 2026 on that card, Chroma's own passes ran 2.12 to 3.69 times as fast in the player, on 1080p and
  2160p video and with Double Movie from 1080p to 2160p. Each plugin's document gives its times and their
  conditions. Sharpen, Chroma, Deband, Downscale, Denoise and Dither gave 1.1.0's pictures in the comparisons there;
  Upscale at exactly 1.5× and 2× on Vulkan can differ slightly, by at most 0.5017 ΔE ITP in its samples, where 1
  marks a potentially noticeable difference.
- Motion: on a 120 Hz display, a 23.976 fps film at 2160p 10-bit shown at 60 pictures a second took 0.58 ms of
  Motion's GPU time per refresh on Vulkan, down from 2.28 ms (RX 9070 XT). In tests on that card with Fit to this
  GPU on Auto, 4K 60 fps clips played at 1.5× to a 10-bit output kept Remove judder and error diffusion in all 12
  visits, where 1.1.0's Motion was turned off as too slow in all 12; the HDR runs came close to the GPU time there is.
- Fit to this GPU follows the new costs. It no longer gives up Chroma for Spline36 or Downscale for Mitchell: measured
  again, they made the frame lighter rarely or not at all. It tries mpv's built-in debanding in Deband's place only at
  Mild or Balanced, on Vulkan, for video of up to 1920 × 1080. It measures every chain one of the plugins runs in,
  and says there too when frames drop. A saved step-down ladder, or a file exported from its planning page, that
  names the two old steps keeps its other steps.
- Room (HDR ▸ Room) runs within the video renderer's colour mapping, and Brightness, Contrast and Saturation within
  its colour conversion, with no step of their own. Under display sync Room runs once per video frame, not at each
  refresh, beside Motion too, and it now also runs on PQ (HDR) outputs of limited range or with other primaries than
  BT.2020; only after your shaders at Output is it a step of its own, with those limits. Beside Motion, the pictures
  Motion makes between two frames change slightly, and a change of Room can show the old level, or one between, for
  about one video frame (42 ms at 24p on 120 Hz), as a change of Brightness or the peak already did.
- Fixed: where the video renderer's own scaler enlarged HDR video in a step of its own (Lanczos chosen in the Rescale
  pipeline editor with Double off, Upscale not running, or Rescale off with your shaders at a scaling stage), the
  tone mapping used the video's static metadata while the status said measured peak, when the player measured the
  peak itself. It follows the measured peak now. With the default settings it happened only where Upscale did not
  run.
- Fixed: a change of picture settings reaches the video renderer whole, so no frame shows part of it.
- Fixed: a native HDR screenshot leaves the measured HDR peak as it is (before, the frames after it started the
  peak's smoothing again), and a screenshot's SDR copy of HDR video leaves Room out.
- Post-processing ▸ Dithering is Auto, Error diffusion or Blue noise (1.1.0's Blue noise · temporal). A static blue
  noise saved in a setting, a preset or a video's own choices reads as Blue noise; Compare's original still shows
  mpv's static blue noise.

**Shader pack**

- Chroma and Upscale come in a file for each GPU API: Chroma's `-vulkan` files for Vulkan and OpenGL and the others
  for Direct3D 11; Upscale's `-vulkan` for Vulkan, `-d3d11` for Direct3D 11 and the plain one elsewhere. For scaling,
  mpv picks the sample profile ending in `-scaling-vulkan` on Vulkan, `-scaling-d3d11` on Direct3D 11 and `-scaling`
  elsewhere. The Chroma files and the sample profiles were checked with the players' mpv build; the pack before was
  tested with mpv 0.41 as published, and other systems and other mpv-based players are not tested.

**Updating from 1.1.0**

- Run this version's installer into the same folder: it closes both players and their browser connection first;
  your settings, viewing history and files of your own in the folder stay.
- Edge and Chrome do not update an extension added through Developer mode. Open `edge://extensions` or
  `chrome://extensions`, turn on Developer mode if it is off, click Reload on the extension's card, then refresh each
  YouTube tab that was open: a tab from before the reload keeps the old page, which no longer reaches the extension.
  For a folder of your own from the extension zip, replace it with this version's first. Until you reload it, the
  extension's menu says it is older than the desktop player.
- Firefox: keep the signed add-on 1.1.0, which works with this player; the changes to YouTube's page above need a
  newer signed add-on, which this release does not have.

**Also**

- The players' mpv build is 20261227.
- The website, luxacris.com, has nine guides, each on one problem and what the player does about it: HDR films on an
  SDR monitor or an HDR TV, banding, low-resolution video on a 4K screen, blocky or noisy video, judder and the
  refresh rate, YouTube in a desktop player, laptops and older graphics cards, surround sound, and shaders for mpv.

**Not in this version**

- Deband for ReShade, the add-on for PC games: its source is in this repository, but it is not released,
  because it has not been tried in a real game.

## 1.1.0 (2026-12-12)

The browser player gets the local player's menus, keys and settings, picture processing on other sites does much
more, the desktop player connects to Firefox, and the local player can save a processed copy of a video.

**Both players**

- One set of picture choices: an HDR or Post-processing choice made in either player is the other's from its next
  video, presets and their rules included; each player's Auto still decides for its own video and display. The
  first start after updating from 1.0.1 brings the two players' choices together.
- Also one setting for both players: Night mode, Maximum volume, Output device and Audio delay; Screenshots'
  format, HDR and folder; Turn on Windows HDR for HDR video; the yt-dlp copy that runs, Browser sign-in and Use my
  yt-dlp config and plugins.
- Post-processing ▸ Brightness and colour: Brightness, Contrast and Saturation, as the extension has them on other
  sites.
- Picture size: Auto crop is greyed, with the reason, for a stream, a disc, a file on a network drive or a video
  with an edit list.
- Subtitles: Size and position ▸ Lower takes text subtitles down to their default place and image subtitles to the
  picture's edge; choosing the second subtitles' track as the main swaps the two.
- A night filter the video renderer does not take says so.
- Neither player prepares picture options for this GPU while the other plays a video.
- Windows HDR that may have been left on before Windows restarted is said once, by whichever player shows first; a
  new version's notice closed in one player stays closed in the other.
- Each entry of a web page's playlist takes the player's options, Browser sign-in included, as it starts; one the
  player does not answer within 15 seconds says to try it again.

**Lux Acris, the player for your own files**

- Processed copy, a seventh menu (Ctrl+7): Save a copy… writes the open video to a new `.mkv` file with the picture
  the player makes of it, in HDR10 or SDR, for a TV or another player. Each sound track is kept as it is, written
  as FLAC, Dolby Digital, Dolby Digital Plus, AAC or Opus in the speaker layout you choose (7.1, 5.1, stereo or mono),
  or left out; each subtitle track is kept, made SRT or
  left out, and one can be drawn into the picture. The whole picture goes in, without Room or Dither. It needs a
  video file on a drive and the Vulkan renderer. A sound file added to the video is left out, and a video played
  as joined parts has its subtitles only drawn or left out.
- A copy that cannot be written stops and says why; an encoder that does not start is named, with what to try.
- In a web page's playlist, an entry you go to after the one before it ended (Next, Previous, a Playlist row, Up
  next) plays from its start instead of staying paused.
- Windows HDR also goes off at the end of a video whose next file is not found, or whose search finds nothing.
- Ctrl+= and Ctrl+- set the Audio delay on the home page too, for the device the next video opens on.

**Lux Acris for the browser**

The browser player, in YouTube's page and in its own window:

- Audio comes first: Now says what plays, and Track lists the video's audio tracks as YouTube names them, each
  with its codec, channels and bitrate; A switches the track and keeps the picture, the time and the quality.
- The local player's Night mode, Maximum volume, Output device and Audio delay. For YouTube's page, choose the
  device in the extension's menu.
- Subtitles/CC: Second subtitles (Shift+S), Text style, Subtitle mode, Brightness in HDR, and Size and position.
- Video: Playback speed, Chapters, Picture size and Screenshots, and Window size in its own and detached windows,
  with the local player's keys. A picture size is kept through a quality change.
- Turn on Windows HDR for HDR video, on by default, as in the local player.
- In its own window, full screen switches the display to the video's rate, with the local player's Refresh rate
  page; in the page, Sync video to the display works too.
- Motion is on Auto where nothing is saved: Remove judder where the display shows the video's frames for uneven
  times, else Off.
- It uses the picture options either player has prepared for this GPU, and prepares the missing ones in the
  background while idle or paused.
- The keyboard's media keys, the Windows media flyout and the lock screen play and pause its video.
- A YouTube video continues where you stopped it, or at the page's time where that is later. Private windows save
  no stop position.
- It runs yt-dlp without your own yt-dlp configuration and plugins unless Use my yt-dlp config and plugins is on
  (off by default), and yt-dlp never updates itself.
- Browser setup's yt-dlp card is the local player's yt-dlp page, with its copies, Deno and Use updates.

YouTube's page:

- A video moved to the desktop player keeps the audio track, the captions and a caption size you changed in
  YouTube's caption options. Moving it back puts the page on the track you were hearing.
- With the picture In the page, YouTube's volume slider and mute button show and set the desktop player's sound,
  up to 100 %. YouTube's volume, mute and speed keys show the player's messages.
- At a video's end, YouTube's countdown, next video, Loop, Replay or end screen follows, and the desktop player
  plays the next video. Ads play in the browser.
- Where the desktop player cannot play a video, the note over the picture says why, with Show log, and stays until
  you close it or another video opens.
- The gear menu offers Double Stream · faster, less faithful, as the window does.
- A picture that finds no place over the page for 3 seconds moves to the detached window, where playback used to
  go back to YouTube.
- Turning the browser sign-in off ends it in the desktop player, also with no YouTube tab open. Each browser,
  browser profile and kind of window has a sign-in of its own.
- A video from a private window is `YouTube video <hidden>` in the desktop player's logs.
- The extension's menu has New versions, with its switch and Download. In Edge and Chrome it says when the
  extension is older than the player.
- In Edge's InPrivate and Chrome's incognito windows the switch shows only once the browser allows the extension
  there; the extension's menu says so.
- Fixed: a press right after a video moves to the desktop player acts; a late answer of the desktop player no
  longer sends the video back to YouTube's own player; the gear menu no longer offers the old value of a setting
  changed elsewhere; the seek-bar preview shows the right picture near a video's end.

The browser player's own window:

- A playlist opened there plays as in the local player, with Playlist, Up next, Shuffle and Repeat; a video that
  cannot open says why while the next one plays.
- The pointer over the seek bar shows YouTube's thumbnail for that moment.
- Video ▸ Browser sign-in, the local player's page, for the addresses you open there.
- Always on top (Shift+T), remembered for this window.

Other sites:

- A site newly turned on starts processed. Artifact removal, Debanding and Sharpening have Auto, which says what it
  picked; Restore's Auto restores video up to 1080p and 1920 × 1200, and leaves 1440p and 4K alone.
- Restore chosen by hand runs on 1440p and 4K video where the graphics card keeps up.
- Noise reduction: Denoise · keeps grain or Denoise · removes grain, off on a newly turned-on site.
- Rescale: Upscale enlarges and Downscale shrinks the picture, in place of the browser's scaling; above 1.6× on
  both axes, Double runs first where the whole chain fits the GPU.
- Fit to this GPU, for each site: on Auto, the default, steps are given up one by one where the graphics card does
  not keep up, and taken back where it does, and the row says how many; Keep my choices gives up none and says
  when frames drop.
- The popup shows Playback info (Input, Fit to this GPU, Output and Renderer) and takes PNG screenshots, without
  subtitles, into the browser's downloads: the picture shown, or an original and processed pair. Not in private
  windows.
- The site's subtitles, shown by the browser, no longer turn processing off where the extension can draw them as
  the browser does, in your Windows caption style.
- Compare original in the popup, and B, show the page's own picture.

Firefox:

- Setup and Browser setup connect Firefox (140 or later, on Windows) to the desktop player. The YouTube switch
  hands a video to the player, In the page or in a detached window, as in Edge and Chrome. Picture processing on
  other sites is off in Firefox.
- In private Firefox windows the switch shows once you allow the add-on there (Run in Private Windows), and the
  browser sign-in stays off.
- In the page follows the page as it scrolls, zooms and goes full screen. Where it cannot run (with Firefox's
  fingerprinting protection), the video plays in a detached window and the page says why.

**Also**

- The players' mpv build is 20261215, with FFmpeg's `ffmpeg.exe` beside `mpv.exe`.
- Where only `http_proxy` is set, the players read an HLS or DASH stream's manifest over HTTPS through it too.

**Not in this version**

- Deband for ReShade, the add-on for PC games: its source is in this repository, but it is not released,
  because it has not been tried in a real game.

## 1.0.1 (2026-12-04)

Fixes and small improvements since 1.0.0.

**Both players**

- Fixed a hang: a player's window could stop responding for good while the player did work in the
  background.
- Menus: a switch's row says what its step does for the video playing. With the switch off, the row
  shows no value; on, it says what runs, or why it does not ("Off · pixel format rgb24 not supported").
  A choice that cannot be taken is greyed and says why on its own row ("Needs Double off").

**Lux Acris, the player for your own files**

- A web page's playlist goes on to the next video also when an entry fails to open before the Playlist
  shows the entries.
- While the player prepares for this GPU, its clips stay out of Windows' media controls, and playback
  and settings keys no longer act on them or change your settings.
- Your subtitle choice is kept when you close a video while its tracks are still loading or a subtitle
  file is being added.
- Remove downloaded yt-dlp… says what it removed and what it left, with the reason.

**Lux Acris for the browser**

- On a page whose video plays in another site's frame (an embedded player), the extension's popup lists
  the page's site and the frames' sites: choose the player's site and turn on picture processing, and its
  video is processed. No new permission.
- Use my browser sign-in no longer promises 1080p Premium: the quality list shows the formats the player
  received, with the sign-in off too.
- Quality ▸ Use my browser sign-in shows what the desktop player reports: if the sign-in did not take,
  the switch is off at once and its row says why. Turning the sign-in off is applied whatever the player
  is playing.
- When a video returns from the desktop player to the YouTube page, the page's note says why playback
  there ended and how the return went.

**Also**

- The README shows three slides of a ten-slide presentation of Lux Acris (`docs/deck/lux-acris.pdf`).

**Not in this version**

- Deband for ReShade, the add-on for PC games: its source is in this repository, but it is not released,
  because it has not been tried in a real game.

## 1.0.0 (2026-12-03)

The first public release. It contains:

**Lux Acris, the player for your own files**

- Plays video files, folders, Blu-ray and DVD folders and images, and `.m3u8` playlists. A folder
  becomes a playlist; series continue with the next unwatched episode.
- Continue watching and Watched on the home page; a video resumes where you stopped, with its audio
  and subtitle choices.
- Opens web addresses: HLS and DASH streams, video files on the web, and pages of sites yt-dlp
  supports (yt-dlp is not included; the player downloads it when you ask).
- Six menus on the console: Audio, Subtitles, Playlist, Video, HDR and Post-processing. Keys can be
  changed.
- HDR output with tone mapping by the player or the display, Windows HDR turned on for HDR video and
  the display's refresh rate matched to the video in full screen (each has a switch), SDR video shown
  correctly on an HDR display, Dolby Vision and sync to the display.
- Audio passthrough over HDMI, Dolby Digital encoding, exclusive mode, night mode and ReplayGain.
- Screenshots, also as an original and processed pair, and as HDR PNG.
- Save diagnostics… and the Playback log for problem reports.

**Lux Acris for the browser**

- A player window for web videos.
- An extension for Edge and Chrome. On YouTube, its switch plays the video in the desktop player,
  inside the page or in its own window, while the page keeps its navigation, comments and
  recommendations. On other sites it processes the picture in the page: Restore, Deband, Double and
  Sharpen, and the levels.

**Picture processing**

- The plugins, in the order they run: Denoise, Restore, Deband, Chroma, Double (Double Movie, with
  Double Stream and Double Max as choices), Upscale, Downscale, Motion, Sharpen and Dither.
- Auto chooses per video; every row says what runs, or that a step is off and why.
- Compare (B) shows the original picture.
- Presets, with rules that choose one by the video and the display.
- Fit to this GPU: when the graphics card cannot keep up, the player gives up steps until the frame fits
  (as shipped, those that lose the least quality first), and says so; where the card has room to spare
  (with matrix cores, on mains power), Double Max doubles in place of Double Movie.
- Your own mpv shaders, checked on your graphics card before they run.
- On graphics cards with matrix cores, the player checks once per card model, driver and version, before a video
  is open, that they give the plain passes' picture and are not slower. Where the picture differs, Restore and
  Double run their plain passes and Double Max is off; where one of the two is slower, that one runs its plain
  passes. The player says why.
- A shader pack for other mpv players: every plugin but Motion, with a sample `mpv.conf`.

**Installer**

- One installer for Windows 10 and 11 (x64), per user, with no administrator rights needed.
- Optional "Open with" and "Play with" entries in Explorer, and the browser connection for Edge,
  Chrome or both.
- Both players say when a new version is out (GitHub's latest release, once a day; it can be turned
  off). They never download or install it.

**Not in this version**

- Deband for ReShade, the add-on for PC games: its source is in this repository, but it is not released,
  because it has not been tried in a real game.
