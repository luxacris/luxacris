# Changelog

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
