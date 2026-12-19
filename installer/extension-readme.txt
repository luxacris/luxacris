Lux Acris for the browser, version $version: the browser extension

This is the extension for Microsoft Edge and Google Chrome. It works with
the player the installer sets up: install LuxAcris-Setup-$version-x64.exe
first, with the browser connection for your browser. The installed copy
holds the same extension, and Browser setup (Start > Lux Acris > Browser
setup) shows its folder. Use this zip to keep the extension in a folder of
your own.

Add it once:

1. Extract this zip to a folder you keep, for example in Documents.
2. Paste edge://extensions or chrome://extensions into the browser's
   address bar.
3. Turn on Developer mode (Edge: left sidebar; Chrome: top-right corner).
4. Click Load unpacked and select the folder named extension, inside
   LuxAcris-Extension-$version (the folder that holds manifest.json).
5. Refresh YouTube and turn on the switch next to the gear.

Keep the folder where it is: the browser loads the extension from it.

In InPrivate and incognito windows the switch shows only once you allow
the extension there: Details on its card, then Allow in InPrivate (Edge)
or Allow in Incognito (Chrome).

To update, replace the extension folder with the newer version's, then
open edge://extensions or chrome://extensions, turn on Developer mode
if it is off, click Reload on the extension's card and refresh each
YouTube tab that was open: a tab from before the reload keeps the old
page, which no longer reaches the extension. An extension added through
Developer mode does not update by itself. Once the player is newer
than this extension, the extension's menu (its button in the toolbar)
says so and what to do.

Licences: the extension's scripts and its page say theirs in their first
lines, and the extension folder holds the texts (its LICENSES folder and
NOTICE). Most files are under the GNU GPL version 3 or later
(extension/LICENSES/GPL-3.0-or-later.txt), manifest.json among them;
processing/denoise.js, processing/deband.js, processing/upscale.js and
processing/downscale.js under version 3 only
(extension/LICENSES/GPL-3.0-only.txt); processing/restore.js,
processing/double.js and processing/sharpen.js under the Apache License,
Version 2.0 (extension/LICENSES/Apache-2.0.txt, extension/NOTICE).
processing/deband.js and processing/denoise.js are generated; their sources
are luxacris/web_deband.py with the player's Deband generator
(luxacris/pmp_deband/) and luxacris/web_denoise.py with the player's Denoise
generator (luxacris/denoise.py), in the Lux Acris
source code: LuxAcris-Source-$version.zip in the same release, at
https://github.com/luxacris/luxacris/releases/tag/v$version. The icons are Material
Design Icons (extension/icons/LICENSE.txt), and the app icons are the
logo, under its own terms (extension/LICENSES/LicenseRef-LuxAcris-Logo.txt).
extension/icons/README.md is documentation, under the Creative Commons
Attribution 4.0 International licence (extension/LICENSES/CC-BY-4.0.txt).
