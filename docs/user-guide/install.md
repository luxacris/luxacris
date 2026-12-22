# Installing Lux Acris

This page covers installing, updating and removing both players, and running them from source. Check
the [system requirements](../../README.md#system-requirements) first.

- [Install](#install) · [Add the browser extension](#add-the-browser-extension) ·
  [yt-dlp and Deno](#yt-dlp-and-deno) · [The first start](#the-first-start) · [Update](#update) ·
  [Uninstall](#uninstall) · [Run from source](#run-from-source)
- Back to the [user guide](../user-guide.md#contents)

## Install

1. Download `LuxAcris-Setup-<version>-x64.exe` with the button on [luxacris.com](https://luxacris.com/) or from the
   [releases page](https://github.com/luxacris/luxacris/releases) and run it. It installs for your Windows user, into
   `%LOCALAPPDATA%\Programs\Lux Acris`, and needs no administrator rights.
2. Choose what to set up:
   - **Browser connections** include Microsoft Edge, Google Chrome and Firefox. Setup selects Firefox by default when it finds it.
     Choose the browsers whose extensions should be able to reach the player.
   - **Local files**: adds the local-files player to Explorer's **Open with** menu for video files
     (your default apps are not changed), and adds **Play with Lux Acris** to a folder's right-click
     menu (on Windows 11 under **Show more options**). Both are on by default.
   - **Shortcuts**: a desktop shortcut for either player, off by default.
3. On the last page, **Open the browser extension setup guide** is ticked: it opens **Browser setup**,
   the guide that adds the extension (below).

The Start menu folder holds both players and **Browser setup**.

Windows may warn about an unknown publisher or an uncommon download:
[what it shows, and why](https://luxacris.com/install.html#warning). Download the installer only from the website or
the [releases page](https://github.com/luxacris/luxacris/releases), and compare its SHA-256 checksum with the `.sha256` file published
beside it.

## Add the browser extension

### Firefox

Use Firefox 140 or later on Windows. Select the Firefox connection in Setup. Browser setup and the
release notes name the signed add-on that works with this player and where to download its `.xpi`.
If you already have that version, keep it. Before a compatible signed add-on is available, you can
set up the connection and add the extension later.

In Firefox, open the add-on's link on [luxacris.com](https://luxacris.com/install.html#firefox), choose **Continue to
Installation**, then **Add**. A downloaded XPI goes in by hand: open `about:addons`, choose **Extensions**, then open
the gear menu and choose **Install Add-on From File…**, select the XPI and confirm. Refresh YouTube and turn on the switch next to the gear. Videos
play in the page, as in Edge and Chrome, with the differences
[COMPATIBILITY.md](../../COMPATIBILITY.md#firefox-on-windows) lists. In-page picture processing is off in Firefox.

In private windows the switch shows only once you allow the add-on there: open it in `about:addons` and set
**Run in Private Windows** to **Allow**. The extension's menu says so while it is not allowed.

### Edge and Chrome

Add the extension once through the browser's Developer mode. **Browser setup** shows
the folder to choose and has buttons to copy it.

1. Paste `edge://extensions` or `chrome://extensions` into the browser's address bar.
2. Turn on **Developer mode** (Edge: in the left sidebar; Chrome: at the top right).
3. Click **Load unpacked** and select the folder Browser setup shows.
4. Refresh YouTube and turn on the switch next to the gear in the player controls.

Keep that folder where it is. Reopen the guide at any time from **Start ▸ Lux Acris ▸ Browser setup**.

In InPrivate and incognito windows the switch shows only once you allow the extension there: **Details** on
its card, then **Allow in InPrivate** (Edge) or **Allow in Incognito** (Chrome). The extension's menu says
so while it is not allowed.

How the extension works on YouTube and on other sites: the
[user guide](../user-guide.md#videos-from-the-browser).

## yt-dlp and Deno

Web pages of video sites open through yt-dlp, a separate open-source program that the installer does
not include. Streams, video files on the web and your own files play without it.

- Use your own copy: `yt-dlp.exe` on PATH or next to the player.
- Or let the player download it: **Browser setup ▸ Download yt-dlp…**, or in the local player
  **Video ▸ Addresses ▸ yt-dlp ▸ Download yt-dlp…**. It asks first, and uses the download only when
  it matches the checksums yt-dlp signs.

YouTube, and some other sites, also need Deno, a JavaScript runtime for yt-dlp. Use your own `deno.exe` on PATH, or
**Download Deno…** in the same places. Both places show the same page: which copy runs (one setting for both
players), updates, and **Remove downloaded yt-dlp…** and **Remove downloaded Deno…** for what the player
downloaded. Follow the terms of each site whose videos you open.

## The first start

The first start on a PC shows **Preparing for this GPU**. The player compiles its picture options for
your graphics card and measures what they cost. It runs again after a new graphics card, graphics
driver or mpv build, and on Direct3D 11 after a Windows update to its compiler.
**Continue in the background** (or Esc) closes it at once; what is left is then
prepared while no video plays. More: [Start playing](../user-guide.md#start-playing).

## Update

Run the newer installer into the same folder. It closes both players and their browser connection
first, removes the files the earlier version installed and copies the new ones. Your settings,
viewing history and files of your own in the folder stay.

Firefox can update the signed extension when the release publishes its update file. You can also add
the newer signed XPI using **Install Add-on From File…**. In Edge and Chrome, open
`edge://extensions` or `chrome://extensions`, turn on **Developer mode** if it is off, click **Reload**
on its card, then refresh each YouTube tab that was open: a tab from before the reload keeps the old
page, which no longer reaches the extension. An extension added through Developer mode does not
update by itself: until you reload it, the browser runs its old code. A restart of the browser brings
the new pages but can keep the extension's earlier background. When a page then asks for something
that earlier background does not know, the note over the video says
`This extension is older than the version in its folder: click Reload on its card in the browser's
extensions page, then refresh YouTube.` (the pages of 1.1.0 said `Unknown extension request.` there).
The extension's menu says so:
`This extension (<its version>) is older than the desktop player (<version>): click Reload on its card
in the browser's extensions page, then refresh YouTube.` The menu runs the files in the folder, so for
the folder Browser setup shows it says this from the first update on; over an extension of 1.0.1, which
cannot give it the player's version, it says `older than the version in its folder (<version>)`. For a
folder of your own, from the release's extension zip, it says the same where you replaced the folder
first, and to replace the folder with the new version's where the player is newer; an extension of
1.0.1 does not say the latter. An extension of a later version than 1.0.1 also says it on the note over
a video from YouTube while that video is not playing, until you close it.

## Uninstall

1. Remove the extension in the browser (**Remove** on its card in `edge://extensions` or
   `chrome://extensions`, or its menu under **Extensions** in Firefox’s `about:addons`).
2. In Windows Settings ▸ Apps, uninstall **Lux Acris**.

Uninstalling removes the program, the browser connection, the Explorer entries and the copies of
yt-dlp and Deno the player downloaded. It keeps your settings, viewing history and logs; where they are
and how to remove them: [PRIVACY.md](../../PRIVACY.md#what-stays-on-your-pc).

## Run from source

You need Python 3.11 or later (64-bit). In a checkout of the source:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Setup creates `.venv`, installs the Python package and yt-dlp, and downloads into `.tools` the player's own
mpv build (from the release of the version you checked out) and Deno, each checked against the digests the
repository pins. Nothing is added to the system PATH.

Then start a player:

- The local-files player: double-click **LuxAcris.cmd**, or run `.\run.ps1 --local "<file or folder>"`.
  Quote paths that contain spaces, `&`, `^` or parentheses.
- The browser player: double-click **LuxAcris-Browser.cmd**, or run `.\run.ps1 "<web address>"`.

The players run the player's own mpv build, the one the installer ships: `.tools\mpv-patched`. A checkout
of a version not released yet has no release to take it from: setup says so, and you build it as INSTALLER.md
("The player's mpv build") describes. Without it, or with a damaged one, the players play nothing and say
why.

Instead of the downloaded runtimes you can put yt-dlp and Deno on PATH, or set `LUXACRIS_YT_DLP` and
`LUXACRIS_DENO` to their executables; `LUXACRIS_MPV` names an mpv to run in place of `.tools\mpv-patched`. A variable that names no file stops with a message that names it; no other copy is used in its place.

To use the extension from a checkout, register the connection for your browser. In Edge and Chrome,
load the checkout’s `edge-extension` folder as in [Edge and Chrome](#edge-and-chrome).

```powershell
powershell -ExecutionPolicy Bypass -File .\install-browser.ps1                  # Edge
powershell -ExecutionPolicy Bypass -File .\install-browser.ps1 -Browser chrome
powershell -ExecutionPolicy Bypass -File .\install-browser.ps1 -Browser firefox
```

For Firefox (140 or later) the script also builds the add-on into `build\firefox-extension`. In
Firefox open `about:debugging`, choose **This Firefox**, then **Load Temporary Add-on…**, and
select `build\firefox-extension\manifest.json`. Firefox removes the add-on when it closes, so
load it again after a restart. In Firefox, picture processing stays off. The checkout needs its
own yt-dlp and, for sites that require it, Deno.
Browser setup’s downloads and update controls are available with the installed player.
([COMPATIBILITY.md](../../COMPATIBILITY.md#firefox-on-windows))

Keep the checkout where it is, or run the script again after moving it.
`install-browser.ps1 -Uninstall` removes the registration. No browser policies are changed.

Building the installer: [INSTALLER.md](../../INSTALLER.md).
