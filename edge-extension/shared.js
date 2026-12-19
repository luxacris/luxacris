// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* Shared by the service worker (Firefox: the background scripts), the popup and isolated content script. */
// Source of the browser capabilities and the files each capability loads.
globalThis.LuxAcrisPackages = {
  "browsers": {
    "chromium": {
      "processing": true,
      "privateSignIn": true
    },
    "firefox": {
      "processing": false,
      "privateSignIn": false,
      "signInData": [
        "authenticationInfo",
        "websiteContent"
      ]
    }
  },
  "processing": {
    "permissions": [
      "scripting",
      "offscreen"
    ],
    "optional_hosts": [
      "http://*/*",
      "https://*/*"
    ],
    "popup": ["processing/logic.js", "processing/sites.js", "processing/popup.js"],
    "worker": [
      "processing/sites.js",
      "processing/read.js",
      "processing/worker.js"
    ],
    "pages": [
      "processing/offscreen.html",
      "processing/offscreen.js",
      "processing/sandbox.html",
      "processing/sandbox.js"
    ],
    "content": [
      "processing/logic.js",
      "processing/chain.js",
      "processing/content.js"
    ],
    "stages": {
      "denoise": "processing/denoise.js",
      "deband": "processing/deband.js",
      "restore": "processing/restore.js",
      "double": "processing/double.js",
      "sharpen": "processing/sharpen.js",
      "upscale": "processing/upscale.js",
      "downscale": "processing/downscale.js"
    }
  }
};
globalThis.LuxAcris = {
  get browser() {
    return String(globalThis.chrome?.runtime?.getURL?.('') || '').startsWith('moz-extension:') ? 'firefox' : 'chromium';
  },
  get capabilities() { return LuxAcrisPackages.browsers[this.browser]; },
  get signInGrant() {
    const data = this.capabilities.signInData;
    return data ? {permissions: ['cookies'], data_collection: data} : {permissions: ['cookies']};
  },
  privateSignInOff(tab) { return !this.capabilities.privateSignIn && tab?.incognito === true; },
  PRIVATE_SIGN_IN_OFF: 'Sign-in is off in private Firefox windows because the desktop player saves sign-in data to a temporary file.',

  // In the page (the attached mode) needs the desktop player to follow this browser's window, and in Firefox the page's
  // place on the screen. Where it cannot run (inPageOff), the switch plays the video in a detached window at once and
  // says why: on the page's note, in short beside the gear's greyed In the page and whole as its tip, and in the popup
  // (design 10 R6). The worker keeps the reason for the browser session (background.js, connect).
  IN_PAGE_BROWSER: {value: 'Not in this browser', tip: "In the page works in Edge, Chrome and Firefox: the desktop " +
    "player cannot follow this browser's window, so videos play in a detached window."},
  IN_PAGE_PLAYER: {value: 'Update the player', tip: 'In the page in Firefox needs a newer desktop player: update it. ' +
    'Until then, videos play in a detached window.'},
  IN_PAGE_HIDDEN: {value: 'Hidden by Firefox', tip: "Firefox's fingerprinting protection (privacy.resistFingerprinting) " +
    'hides where the page is on the screen, so videos play in a detached window.'},
  // Why In the page cannot run, or null: from the native host's status (`inPage`, whether the player follows the window
  // of the browser that started the host; a host from before says nothing, and Firefox's In the page needs a newer one:
  // only a reply the host gave says that, which carries the request's id, not a request it never answered) and from
  // the page (Firefox hides its place: overlay.js, hidesPlace).
  inPageOff(status, placeHidden) {
    if (status?.inPage === false) return this.IN_PAGE_BROWSER;
    if (this.browser !== 'firefox') return null;
    if (status && 'requestId' in status && typeof status.inPage !== 'boolean') return this.IN_PAGE_PLAYER;
    return placeHidden ? this.IN_PAGE_HIDDEN : null;
  },

  // Picture processing (processing/) needs the browser to say what colours a video's frames have: Firefox says
  // nothing (no colour space at all), so an HDR video could not be told from SDR. In Firefox the popup shows the
  // processing off with PROCESSING_OFF and asks for no site; the content script turns off any video whose
  // frames carry no colour information at all ('colours-unknown', processing/logic.js) in any browser.
  get processing() { return this.capabilities.processing; },
  PROCESSING_OFF: 'Picture processing needs Edge or Chrome: Firefox does not say whether a video is HDR.',
  // Edge and Chrome run the extension they loaded until it is reloaded, while the installer replaces the player's copy
  // of its files in place; Firefox's add-on is a signed release of its own, which Firefox updates (nothing is said
  // there). What this extension is behind and the step that brings it up to date, or null: its folder newer than what
  // runs (`loaded`: its manifest as loaded, `folder`: the manifest in its folder now; the desktop player's own copy
  // where the player's version is the folder's), or its folder what runs but older than the player's (a folder of
  // the viewer's own, from the release's zip). A version that does not read counts as none.
  older(loaded, folder, player) {
    if (this.browser === 'firefox') return null;
    const parts = v => /^\d{1,9}(\.\d{1,9}){0,3}$/.test(v ?? '') ? [...v.split('.').map(Number), 0, 0, 0].slice(0, 4) : null;
    const below = (a, b) => {
      const [x, y] = [parts(a), parts(b)];
      const i = x && y ? x.findIndex((n, k) => n !== y[k]) : -1;
      return i >= 0 && x[i] < y[i];
    };
    if (below(loaded, folder))
      return {behind: player === folder ? 'player' : 'folder', version: folder, step: this.OLDER_RELOAD};
    return folder === loaded && below(loaded, player) ? {behind: 'player', version: player, step: this.OLDER_REPLACE} : null;
  },
  OLDER_THAN: {player: 'the desktop player', folder: 'the version in its folder'},
  // A request the worker does not know: the page runs the extension's folder and the worker an earlier version's
  // code. Edge and Chrome keep running a worker's code through an update of its folder and a restart of the browser,
  // until the extension is reloaded, while its pages and its manifest are the folder's. A worker of 1.1.0 or before
  // said it in words of its own (UNKNOWN_BEFORE), which the page reads as the same.
  get WORKER_OLDER() { return this.olderLine({behind: 'folder', step: this.OLDER_RELOAD}); },
  UNKNOWN_BEFORE: 'Unknown extension request.',
  // The page's controls the worker hands to the player as they are (background.js): one list for the page and the
  // worker; the player takes each (browser_protocol.validate).
  CONTROLS: ['pause', 'seek', 'seekBy', 'speed', 'picture', 'preview', 'quality', 'subtitle', 'audio', 'volume', 'mute',
    'compare', 'fullscreen', 'mode', 'subtitleDelay', 'subtitleStyle', 'subtitleText', 'secondSubtitles', 'subtitleMode',
    'info', 'display', 'key', 'preset', 'page', 'view'],
  OLDER_RELOAD: "click Reload on its card in the browser's extensions page, then refresh YouTube.",
  OLDER_REPLACE: "replace its folder with the new version's, then click Reload on its card in the browser's extensions " +
    'page and refresh YouTube.',
  // The line: the menu's with the versions (`loaded` given), the page's (its notice form, content.js) without, as the
  // site's scripts read its document.
  olderLine(older, loaded) {
    const than = this.OLDER_THAN[older.behind];
    return loaded ? `This extension (${loaded}) is older than ${than} (${older.version}): ${older.step}`
      : `This extension is older than ${than}: ${older.step}`;
  },
  // Whether a reply to a status ends the playback's session (the worker's ownership, the page's switch): an error
  // the player gave, or no answer from it (closed, refused, the connection lost, the extension gone). A busy one, the
  // player there and its answer late (the host's `busy`), keeps it: the next status asks again.
  sessionEnds(reply) { return !reply?.busy && (!reply?.ok || !!reply.error); },
  // The page's line where what YouTube does after a video's end does not follow at once, by the reason the YouTube
  // player's window is told with it (content.js, followNote; the player's copy: browser_bridge.FOLLOW_NOTES).
  FOLLOW_NOTES: {
    ad: 'YouTube is playing an ad in the browser.',
    unavailable: 'YouTube cannot play the video in the browser.',
    blocked: 'Open the YouTube tab or turn off the switch to continue.',
    prompt: 'YouTube is waiting for you in the browser.',
  },
  // A site we never process: YouTube plays in the desktop player instead.
  excluded(url) {
    try {
      const u = new URL(url);
      if (!['http:', 'https:'].includes(u.protocol)) return 'page';
      return /(^|\.)youtube\.com$|(^|\.)youtube-nocookie\.com$|^youtu\.be$/.test(u.hostname) ? 'youtube' : null;
    } catch { return 'page'; }
  },
  // Whether an event comes from the user (a click, a key) and not from a script of the page: the
  // injected controls live in YouTube's page, whose scripts could click them (turn the sign-in on,
  // delete a preset, send a control to the player). Only the browser sets isTrusted.
  trusted(event) {
    return event?.isTrusted === true;
  },
  videoId(value) {
    try {
      const url = new URL(value);
      if (url.protocol !== "https:" || !["www.youtube.com", "m.youtube.com", "youtube.com", "youtu.be"].includes(url.hostname)) return null;
      if (url.username || url.password || (url.port && url.port !== "443")) return null;
      const id = url.hostname === "youtu.be" ? url.pathname.slice(1)
        : url.pathname === "/watch" ? url.searchParams.get("v")
        : /^\/(shorts|live)\//.test(url.pathname) ? url.pathname.split("/")[2] : null;
      return /^[\w-]{11}$/.test(id || "") ? id : null;
    } catch { return null; }
  },
  // A storyboard sheet the seek preview may load: HTTPS from YouTube's image host only (the
  // player checks the same before it sends one).
  storyboardUrl(value) {
    try {
      const url = new URL(value);
      return value.length <= 2048 && url.protocol === "https:" && !url.username && !url.password &&
        (!url.port || url.port === "443") && (url.hostname === "ytimg.com" || url.hostname.endsWith(".ytimg.com"));
    } catch { return false; }
  },
  timestamp(value, missing=0) {
    const url = new URL(value);
    const text = url.searchParams.get("t") || url.searchParams.get("start");
    if(!text) return missing;
    if (/^\d+(\.\d+)?$/.test(text)) return Math.min(604800, Number(text));
    const match = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/.exec(text);
    return match ? Math.min(604800, Number(match[1] || 0) * 3600 + Number(match[2] || 0) * 60 + Number(match[3] || 0)) : missing;
  },
  // The desktop player's position now: its last status plus the time since that status was
  // taken (receivedAt, set by content.js), while it plays. The status comes once a second;
  // without this the clock skips and stalls. A silent player stops advancing after 2 s; a
  // seek the player has not reached yet (`seeking`: it reports the target) stands still.
  livePosition(state, now = Date.now()) {
    const position = Number.isFinite(state?.position) ? state.position : 0;
    if (!state || state.paused || state.loading || state.buffering || state.seeking || !Number.isFinite(state.receivedAt)) return position;
    const elapsed = Math.max(0, Math.min(2, (now - state.receivedAt) / 1000));
    const live = position + elapsed * (state.speed || 1);
    return state.duration > 0 ? Math.min(state.duration, live) : live;
  },
  chapterAt(chapters, time) {
    return chapters?.find(c => time >= c.start && time < c.end) || null;
  },
  // The desktop player's volume (0-100) for a page video's volume (0-1). A page video's volume
  // multiplies its samples; mpv cubes its volume first (50 is 1/8, -18 dB): the cube root plays
  // the page's level (0.5, -6 dB, is 79).
  playerVolume(volume) {
    return Math.round(100 * Math.cbrt(Math.min(1, Math.max(0, Number(volume) || 0))));
  },
  // The whole level of YouTube's slider (1-100, the levels it holds) at or above the desktop player's volume (0-100,
  // at most 100 in the page): playerVolume's inverse, never 0, which YouTube's slider shows as silence.
  pageLevel(volume) {
    const player = Math.round(Math.min(100, Math.max(0, Number(volume) || 0)));
    return Math.max(1, Math.ceil(player ** 3 / 10000));
  },
  // The page's own reload at an address (content.js: a page video that did not come back).
  reload(url) {
    location.replace(url);
  },
  clock(value) {
    const n = Math.max(0, Math.floor(value || 0));
    return (n >= 3600 ? Math.floor(n / 3600) + ":" : "") +
      String(Math.floor(n / 60) % 60).padStart(n >= 3600 ? 2 : 1, "0") + ":" + String(n % 60).padStart(2, "0");
  }
};
