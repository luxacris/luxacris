# Privacy

Lux Acris has no account, no server and no telemetry. It sends nothing about you, your PC or what
you watch to the Lux Acris authors. Others receive only what the table below lists. There are no analytics, no
crash reports and no advertising.

The players use the network only for five things:

1. **What you play.** When you open a web address, the player fetches it from that site.
2. **Downloads you ask for.** yt-dlp and Deno are not included. The player downloads them from
   GitHub only when you ask.
3. **Keeping those downloads up to date.** Both installed players check GitHub once a week for a newer
   yt-dlp, for the copy the player downloaded only. When an update of the player names a newer Deno,
   a player downloads it half a minute after its next start, for the Deno the player downloaded only. One
   switch turns both off.
4. **New versions.** Once a day the installed players ask GitHub for the latest release of Lux
   Acris and tell you when a newer one is out. They download and install nothing. A switch turns it
   off.
5. **YouTube's seek-bar previews.** In its own window, the browser player loads YouTube's thumbnails of
   the video playing when you point at the seek bar.

This page describes version 1.1.0. The details follow.

## When the network is used

| What | When | Who is contacted | What they receive |
|---|---|---|---|
| Playing a web address | When you open one: **Open URL…**, a link dropped on the window, or the **Lux Acris** switch on YouTube | The site and the servers it sends the player to | What any video player sends: the request, your IP address, request headers you set yourself, and cookies only if you turn on a sign-in (below) |
| Pages of video sites | When you open a page rather than a stream or a file | The site, through yt-dlp | As above. yt-dlp is a separate program; the player runs it only for the page you opened |
| Seek-bar previews on YouTube | When you hover over the seek bar in the page or the player's own window | YouTube's image servers | The address of an image containing several thumbnails identifies the video. YouTube also receives the IP address the request comes from. In the page, your browser loads the image with its own request headers. In its own window, the player sends a fixed label naming Lux Acris, without cookies or sign-in details. |
| **Download yt-dlp…** | When you choose it, on the yt-dlp page (in the local player under **Video ▸ Addresses ▸ yt-dlp**, and in **Browser setup**), until the player has downloaded a copy | GitHub (yt-dlp's official releases) | A request for the latest release and its files. No video address and no account data |
| **Check for updates**, **Update** | When you choose them, on the same page in either place; Update only for the copy the player downloaded | GitHub, as above | As above |
| **Download Deno…** | When you choose it, on the same page in either place, while no Deno is found | GitHub (Deno's official releases) | A request for the Deno release this version of the player names |
| **Update Deno** | When you choose it, on the same page in either place, after an update of the player names a newer Deno | GitHub, as above | As above |
| **Use updates** | Both installed players: once a week for the yt-dlp the player downloaded, and half a minute after a start once an update of the player names a newer Deno, for the Deno the player downloaded. On by default; the switch is on the yt-dlp page once the player has downloaded yt-dlp or Deno, in the local player and in **Browser setup** (one setting for both players) | GitHub, as above | As above |
| Subtitles on other sites, with picture processing on | While a subtitle track the browser shows is selected on a site where you turned picture processing on, once the browser has loaded its file and the extension draws the processed picture, also before the first subtitle appears: the subtitle file, and a style sheet of the page's from another site that the page cannot read with the style sheets it imports, each once per address while the page is open. A style sheet whose own load failed may still get that one request. No redirect is followed | The site that served the file or sheet. Where the browser's cache holds a subtitle file, the cache answers and the site sees no new request | The file's address, with any query, and the IP address the request comes from. No cookies, no Referer and no sign-in. A style sheet from another site is asked for with the origin "null", naming neither the page nor the extension; the address the site already served may itself name the page |
| **Tell me about new versions** | Both installed players: at most once a day, half a minute after one starts, or when you turn the switch on in the local player. On by default; the switch is in the local player under **Video ▸ New versions**, under **Browser setup ▸ More options** and in the extension's menu (one setting for both players) | GitHub (the API of the Lux Acris repository, `api.github.com`) | A request for the latest release, with your IP address and a user agent that names the player's version (`LuxAcris/<version>`). No identifier, no settings and nothing about your PC. **Download** on the notice opens the release page in your browser. The extension's menu and the note on YouTube read the last result and the player's version from the player on your PC; they ask nothing online. The note on YouTube shows no version number |

In its own window, the player keeps YouTube thumbnails in memory for the current video. It does not log their addresses.

The downloads of yt-dlp and Deno send the user agent `LuxAcris-component-updater`, with no version,
no identifier and nothing about your PC. Downloads are used only when they match the checksums their
publishers sign or the player pins. Your own copies of yt-dlp and Deno are never changed.

**Not contacted:**

- **Installing new versions of the players.** The players only say that a new version is out (above);
  they never download or install it. To update, install the new version yourself from the
  [releases page](https://github.com/luxacris/luxacris/releases).
- **mpv security updates.** The players have a switch for them (**Automatically install mpv security
  updates**, under **Browser setup ▸ More options**), but this version has no update address, so the
  switch is off and greyed, and nothing is contacted.
- **The installer** downloads nothing.

## What never uses the network

- Your own files, folders, discs, playlists and subtitle files, and their seek-bar previews.
- All picture processing: the plugins run on your graphics card.
- **Preparing for this GPU** and **Fit to this GPU**: they measure your graphics card on your PC.
- **Save diagnostics…**, the **Playback log**, the test pack and **Save a copy…** (the local player's
  **Processed copy**): they write files on your PC and send nothing.
- The connection between the browser extension and the player. It is the browser's native
  messaging and a named pipe for your Windows user only, with no network port.
- Picture processing on other sites: the extension processes the video in the page, on your graphics
  card.

## Sign-in and cookies

Both sign-ins are off by default.

- **Browser sign-in: Video ▸ Addresses ▸ Browser sign-in in the local player, Video ▸ Browser sign-in
  in the browser player's own window**, one setting for both players. yt-dlp reads the cookies of the browser
  you choose, on your PC, for the sites you list, and sends each listed site its own cookies, so the
  site sees your account. For such a video, yt-dlp also sends matching cookies to the sites that
  page redirects to or embeds. The player keeps and logs none of them. The browser player uses it for the
  addresses you open in its own window and the videos of their playlists that are on a listed site, never for
  a video a browser hands over to it, also once that browser has closed. In both players each video, and
  each video of a playlist, reads the setting as it opens. Your own yt-dlp configuration adds no sign-in
  beside the player's ([Other programs and sites](#other-programs-and-sites)).
- **The browser player: Quality ▸ Use my browser sign-in**, in the gear menu over a YouTube
  video. The extension reads that tab's youtube.com cookies and gives them to the player on your PC,
  fresh with each video. The player keeps one browser sign-in at a time, the one that came with the last
  video a browser handed to it, in a file in your Windows temporary folder for yt-dlp. An address you open
  in the player's own window (and a playlist's videos opened there) uses it too, except on a site Browser
  sign-in lists while it is on: there Browser sign-in is used in its place, never both.
  The player stops using the file and tries to delete it when you turn the sign-in off (the switch, or
  **Browser sign-in** in the extension's toolbar menu), when the next video handed to it brings the sign-in
  of the browser that hands it over, or none, and when it closes. A video that used the sign-in and is
  still playing reloads without it. Closing the tab does not end the sign-in of an ordinary window, nor
  does closing the browser while the player's own window plays on. If the player does not answer, the
  extension asks it again until it does, while the browser runs and when it next starts; closing the player
  ends the sign-in too. With a desktop player of the same version as the extension, turning the sign-in off
  in one browser, browser profile or kind of window ends only the sign-in that one gave; an earlier player
  ends whichever sign-in it holds. Removing or turning off the extension does not end an ordinary window's
  sign-in: turn the sign-in off first, or close the player. If yt-dlp still holds the file or writes it
  back, the player tries again when the video loads and at close. At its next start the player tries to
  remove files left by a crash.
  In Edge InPrivate and Chrome incognito windows, turning sign-in on uses the same temporary-file
  mechanism. That sign-in also ends when its tab closes or leaves YouTube, when the switch takes the video
  back, when you open something in the player's own window, when the extension is updated, turned off or
  removed, and when the browser closes. Sign-in stays off in private Firefox windows so their cookies
  never go to the player. Cookies are never logged.

## The browser extension

The extension asks for these permissions at install: native messaging (to talk to the player),
storage (its settings), scripting (Edge and Chrome), the active tab, alarms (to ask the player again to stop
using a browser sign-in, until it does), offscreen documents (Edge and Chrome: a page of its own with no address, to
read another site's subtitle style sheet for picture processing) and access to YouTube's pages (`youtube.com`,
`www.youtube.com`, `m.youtube.com`). Cookies is an optional permission, for
**Use my browser sign-in** alone: the extension holds it only after you allow **Browser sign-in** in
its toolbar menu, and gives it back when you turn that off, or turn the sign-in off in every kind of
window that had it on. It runs on YouTube pages. On any other page where picture processing is not on, it
does nothing until you open its toolbar menu. Opening the menu reads, in that page and in its frames
from sites the extension already has access to: which site each comes from, the sites and sizes of
the frames it shows, and how picture processing is running there. Turning picture processing on
reads those sites once more, to start it only where it is on. None of this is kept or sent. When
picture processing starts on a site, the extension asks the player's browser connection on this PC for your
caption style from Windows (Settings ▸ Accessibility ▸ Captions), to draw the site's subtitles over the processed
picture as the browser does. The browser connection reads it from Windows and passes it to the extension; the
extension keeps it in memory, at most until the browser closes, and sends it nowhere. The page cannot read it; it can tell
only whether picture processing runs while its subtitles show. To draw a site's subtitles as the browser does, the
extension reads that page's subtitle file and style sheets again, as **When the network is used** says; it keeps what
it reads in memory while the page is open, uses it for the subtitles alone, and sends it nowhere. Picture
processing runs on a site only after you turn it on for that site, which asks the browser for access
to that site alone. While the browser asks, the extension remembers that site and the tab, so that
your yes turns it on even if the browser closes the menu meanwhile. You can take the access back at
any time. The screenshots its menu takes there are made in the page and handed to the browser's downloads,
named after the video's title as the site gives it to the media controls, else the page's title, and the time in
the video; the extension keeps and sends none of them. In private
windows they are off: the browser would list them among the downloads of its normal windows.

Firefox’s install prompt lists browsing activity and website activity for the video address and
playback actions sent to the player on your PC. Optional browser sign-in also asks for cookies,
authentication information and website content. Taking back any part turns sign-in off and gives
back the remaining permissions. Firefox contacts GitHub for the signed add-on’s update feed and file.
GitHub receives the update request and your IP address.

The extension makes no network requests of its own, apart from the seek-bar preview pictures and the reads of other
sites' subtitle files and style sheets above.
What it keeps stays in the browser on this PC, in the extension's own storage; it is not synced to
your browser account, and removing the extension deletes it:

- whether **Use my browser sign-in** is on (for ordinary windows and, in Edge and Chrome, for private windows), and,
  until the browser closes, the playback location, which tab plays in the player with its video's ID and, once you
  close the note that says the extension is older than the player, the extension's version, so the note stays
  closed for it;
- for **Use my browser sign-in**, a random identifier for each kind of window, which tells the player whose sign-in
  it holds, and the kinds of window whose sign-in the player has not yet confirmed it stopped using;
- the caption size it last read from YouTube's caption options, or YouTube's Reset with the time YouTube saved it,
  so that it sends the player a size only where you changed it on YouTube since: one for each of YouTube's sites
  (www.youtube.com, m.youtube.com) in the browser profile and, in Firefox, in each container; a private window's
  only until the browser closes;
- while the browser asks for a site's access after you turned on **Picture processing**, that site and
  the tab: until the browser's yes, until the menu hears its no, or until you open the menu again,
  and never after the browser closes;
- the sites where **Picture processing** is on now, each with its choices. Turning it off for a site,
  or taking the site's access back in the browser, removes the site and its choices from the list,
  so the list is no record of the sites you have visited;
- how long each processing step took on your graphics card, for **Fit to this GPU**: the graphics card's name, the
  browser, the video's size and the size it was drawn at, the steps, the time they took or why a step could not be
  made, and when that was stored, without the site. At most 200 such records, the newest. A record counts for 30
  days (a time too slow for the video, or a failure, for a day) and stays stored until the extension stores
  another, which drops those past 30 days, or until **Time again** in the extension's window (its button in the
  browser's toolbar) deletes them all.

While its toolbar menu is open, the extension asks the desktop player, if it runs, for the names of your audio
output devices, to list them under **Output device**. It keeps none of them, and they never reach YouTube's page:
the gear menu there names no device.

The extension's controls on YouTube act only on your own clicks and keys: a script of the page
cannot press them. When you turn on the switch, the desktop player takes the page's volume and mute, the audio
track YouTube's player plays, the captions it shows (on or off, their language, and whether they are YouTube's
automatic captions), and the caption size you changed in YouTube's caption options since the extension last read
them (above), with the time YouTube saved them; the extension reads the size from YouTube's own record of it in
your browser. The YouTube player keeps in its settings on your PC when its own size was last set, by you there or
from YouTube, to tell which came last. It keeps the captions read at the switch, and your YouTube interface's
language, in memory only, with that playback: they go when you turn off the switch, when the player's own window
opens something, at your next switch, and, from a private window, when its browser closes or the extension is turned
off. None of it leaves your PC.
It follows changes you make with YouTube's volume slider, mute button or M key. While the video plays in the page,
YouTube's slider and mute button in the open page show the desktop player's sound; YouTube's own volume and mute, with
any change you make on those controls, come back whenever YouTube's own player plays again. At the end of a recording the page plays its last moment
silently and out of view. YouTube can receive that progress and record the video as watched.
YouTube chooses the next video and plays any ads on the page with the sound you set on YouTube. The icons the controls show must be loadable by the YouTube page, which displays them; the
browser gives them an address that changes with each browser session, so a page cannot load them
from a fixed address to test for the extension. YouTube can still see the extension's controls in
its page while it runs there.

The player accepts only checked YouTube addresses and a fixed set of playback controls and player
settings from the extension: it cannot open your files or run other commands.

## What stays on your PC

| What | Where |
|---|---|
| Settings of both players | The registry, `HKCU\Software\LuxAcris` |
| The local player's viewing history and resume positions and its seek-bar preview cache, and the notes both players use to put Windows HDR and the display's refresh rate back after a crash | `%LOCALAPPDATA%\LuxAcris\Local` |
| YouTube videos stopped at least 30 seconds in and before the final stretch: only the video ID and playback position | `%LOCALAPPDATA%\LuxAcris\Local\library.youtube.sqlite` |
| Recent addresses (off by default) | The local player's settings, without sign-in names and passwords and without what follows `?` or `#`, except that a YouTube address (`youtube.com`, `www.youtube.com`, `m.youtube.com`, `music.youtube.com`, `youtu.be`) keeps its first `v`, `list` and `index`: a video alone is kept as `https://youtu.be/ID`, a video in a playlist as `https://<host>/watch?v=ID&list=LIST&index=N`, a playlist as `https://<host>/playlist?list=LIST` |
| Logs | `%LOCALAPPDATA%\LuxAcris\Logs`: at most three files of 2 MB each per player (`local.log`, `youtube.log`), and the same for the browser player's log of its picture in the YouTube page (`overlay.log`: when it was shown, moved or hidden, where on the screen, and why). Web addresses in them are left out (a YouTube address can keep its video ID as described below), and so is a yt-dlp search with what it looked for; your user folder is written as `%USERPROFILE%`; file names stay, and a line for dropped frames can hold the file name of a program whose window came to the front just before them (`example.exe`). When a player cannot start or closes unexpectedly, its last error output goes to `startup-error.txt` (the browser player) or `startup-error-local.txt`, without file and folder names, web addresses, searches or your user name, as in Save diagnostics |
| The GPU measurements | `%LOCALAPPDATA%\LuxAcris\gpu-fit.json` |
| The yt-dlp and Deno the player downloaded, and the last check for a new version (when, and the latest version) | `%LOCALAPPDATA%\LuxAcris\Updates` |
| Shader caches, copies of your own shaders that mpv loads, and the sign-in cookie file while it is in use | `%TEMP%\LuxAcris` |
| Screenshots you take in either desktop player (in the browser player's window or with the switch on in YouTube's page) | `Pictures\Lux Acris`, or the folder you choose (one folder for both players); each is named after its video (the file's name, a web video's title; a YouTube video from a private window, or one the player cannot tell is not private, is named `Private video`) and the time in it. The player saves them in that folder and uploads none of them |
| The test pack, when you run it | `Documents\Player test pack <date> <time>.zip` (below) |
| A processed copy while it is written | Beside the file you chose: `<name>.part` and the folder `<name>.pieces` (about twice the copy's size). In `%TEMP%\luxacris-copy-*`: the copy's settings (a copy of the local player's), the video's state for it and its renderer's log. In `%LOCALAPPDATA%\LuxAcris\Local\copies`: a record of the copy (the file's path, its process, that folder). All removed when the copy ends; after a crash, when a player starts or makes its next copy. Its log, `copy.log`, with the players' logs in `%LOCALAPPDATA%\LuxAcris\Logs`, names the file, the video's tracks and the shaders |

The browser player uses these positions to continue a video in the page or in its own window. It forgets
the position in the last 5% of a video, or in the last minute of a video longer than two minutes.
Live streams have no saved position. InPrivate, incognito and other private windows skip saving and resuming.
The same applies when the extension cannot tell whether the window is private, including with an older extension.
For these windows the Playback log shows `YouTube video <hidden>`, including when the video fails to open.
The player keeps that protection through quality changes, a return to the page and retries from the Open box.
A link to the same video can specify a start time without saving a stop position.
If the player cannot identify the video in a YouTube address you enter, it keeps the current protection.
This protection lasts until you open another video or close the player. A new hand-off uses the sending tab's privacy setting.
The log can still show the playback position at hand-off or release, where the picture was shown,
dropped frames, renderer restarts and the kind of error. While that source is protected, the player keeps the video's
ID, address and title out of its automatic logs and hides messages from mpv or yt-dlp that could identify it.
If a custom mpv hook writes a new message after ordinary playback starts, that message can appear in
the ordinary video's log. Its crash report hides raw error
output from the private hand-off until the renderer receives an ordinary source, including while
the page has playback back.

For an ordinary browser tab, the Playback log shows the video ID in its heading and in the text you
copy or save. The same applies if you open an address of another video and the player recognises its
YouTube ID. The automatic log file can name an ordinary video in a warning or a failure. A video
that plays without a warning leaves no ID there.
The local player can also log a video by ID. Older log files can still contain IDs.
Where your own yt-dlp configuration and plugins run ([Other programs and sites](#other-programs-and-sites)),
they run for private windows' videos too. A file you ask yt-dlp to write can contain the ID, address or title.

**Open URL…** in the local player reads the clipboard when it opens, to offer the address it holds; it keeps nothing of it
unless you open it. **Clear viewing history…** on the local player's
home page removes the local history and both players' resume positions, an older history it could not read, and the
seek-bar preview cache. Uninstalling removes the
`Updates` folder, which every copy of the players on your Windows account shares, a copy run from
its own folder too (it downloads yt-dlp and Deno again when you ask). Uninstalling keeps your
settings, history, logs and screenshots; delete the folders and the registry key above, and `%TEMP%\LuxAcris`, to remove them. The installer's own entries in the registry
(the file types and folders the local player opens, the browser connections you chose in Setup) name the players' programs. Firefox uses the current-user
registry key `HKCU\Software\Mozilla\NativeMessagingHosts\com.luxacris.player`. Its value points to the
host manifest in the installation folder.

**Shown by Windows.** The media flyout and lock screen show the local player's file name
or web video title. The YouTube player shows the video title, or **Video** until it has a
title. For a video from a private window it sends **Private video**. For a local file opened
in that window it shows the file name. The YouTube player sends no channel name or video
artwork. While the tab holds the controls, the browser shows its own name and can supply its
own private browsing label or image. The browser also shares the playback position and
duration, including in a private window, as it does for YouTube's own player. YouTube supplies
its own information while its player has control, including during a browser ad.

Other programs on the PC can read the current media session. Windows documents how to clear
the displayed metadata and gives no guarantee about how long Windows or another program keeps
a copy. The media controls have no switch.

The local player's taskbar jump list, **Continue watching**, lists the videos you watched last,
as its home page does. Windows keeps the list in its own files for the taskbar. The list has
no switch. Removing a video from **Continue watching** removes it from the jump list too.

yt-dlp and Deno keep caches of their own (yt-dlp's by default under `%USERPROFILE%\.cache\yt-dlp`).

## Diagnostics you send

When you report a problem, you choose what to attach.

- **Save diagnostics…** leaves out file and folder names, web addresses, searches and video IDs (yt-dlp's
  messages keep the site's name, not the video's ID) and your user name. That holds for every part of it, mpv's recent warnings too: a
  subtitle, an audio file, a playlist or a shader they name keeps only its type (`<file .srt>`), and
  your own shaders are listed as `user shader 1`, `user shader 2`. The names of your displays,
  graphics cards and audio devices stay. The video's title, its chapter's title and the site
  **Browser sign-in** is used for are left out too. What can remain: the video's file name
  without its extension where it stands alone (a short one such as `HDR` would otherwise blank
  that word everywhere), a bare file name of a type the player does not know (`Our Wedding.xyz`)
  and a track's own title. Its first lines say what it holds.
- The **Playback log**'s **Copy** and **Save…** leave out web addresses and searches (a YouTube address can keep its video ID
  for ordinary playback as described above) and write your user folder as `%USERPROFILE%`. File names stay in it, and so does the file name of a program whose window came to the front just before dropped frames (Save diagnostics writes "another program" in its place).
- **The test pack** (`luxacris-core.exe --test-pack`, [COMPATIBILITY.md](COMPATIBILITY.md#test-pack-another-pc))
  checks your graphics card on clips it makes itself and writes a zip to send back: a summary, the
  results, the diagnostics above, mpv's logs and the frames that came out wrong, from those clips. Like
  Save diagnostics it holds no file or folder names, no web addresses, searches or video IDs and no user name. It stays on your PC until you
  send it yourself.

Read a file before you attach it to a public issue.

## Other programs and sites

yt-dlp, Deno, GitHub and the sites you watch follow their own privacy policies.

- Neither player runs yt-dlp with your own yt-dlp config files and plugins unless you turn on **Use my
  yt-dlp config and plugins** (off by default, one setting for both players: **Video ▸ Addresses** in the
  local player, **Video ▸ Browser sign-in** in the browser player's own window). Even then the sign-in the
  player uses (Browser sign-in, or one a browser handed over) is the only one yt-dlp takes: a cookie option
  of yours applies only where the player uses none, and yt-dlp never updates itself.
- The local player's **Extra arguments** pass yt-dlp options of your own.

Your own yt-dlp settings and plugins may do more than the player asks. Follow the terms of each site
whose videos you open.

## Questions

Open an [issue](https://github.com/luxacris/luxacris/issues) ([CONTRIBUTING.md](CONTRIBUTING.md)).
