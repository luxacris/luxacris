// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* Which sites get picture processing: the per-site settings in storage.local `sites`
   ({origin: settings}), and the content script registered for the sites that are on and whose
   host permission the user granted. Used by the popup and the service worker; only the service
   worker registers the content script (sync). The list holds only the sites that are on: a site
   turned off, or whose access the user took back, is removed with its settings (`remove`, `sync`),
   so it keeps no record of the sites once visited (PRIVACY.md). */
globalThis.LuxAcrisSites = (() => {
  const ID = 'luxacris-processing';
  // The content script itself; a plane stage's script is injected into a frame only when that
  // frame's site asks for the stage (STAGE_FILES, through the service worker).
  const FILES = ['processing/logic.js', 'processing/chain.js', 'processing/content.js'];
  const STAGE_FILES = {deband: 'processing/deband.js', restore: 'processing/restore.js', double: 'processing/double.js',
    sharpen: 'processing/sharpen.js'};
  const EXCLUDE = ['*://*.youtube.com/*', '*://youtube.com/*', '*://*.youtube-nocookie.com/*', '*://youtu.be/*'];
  const pattern = origin => {
    const u = new URL(origin);
    return `${u.protocol}//${u.hostname}/*`;
  };
  async function all() {
    const {sites} = await chrome.storage.local.get('sites');
    return sites && typeof sites === 'object' ? sites : {};
  }
  async function set(origin, changes) {
    const sites = await all();
    sites[origin] = {...(sites[origin] || {}), ...changes};
    await chrome.storage.local.set({sites});
    return sites[origin];
  }
  // Forgets `origin`: picture processing is off there, and its settings go with it.
  async function remove(origin) {
    const sites = await all();
    if (!(origin in sites)) return;
    delete sites[origin];
    await chrome.storage.local.set({sites});
  }
  // Whether the extension may run on `origin`: asked per site, so a broader grant the user gave
  // in the browser ("On all sites") counts too.
  async function granted(origin) {
    try { return await chrome.permissions.contains({origins: [pattern(origin)]}); } catch { return false; }
  }
  // Whether a frame at `url` is on a site that is on and allowed (the service worker checks a
  // stage request against this).
  async function allowed(url) {
    let origin;
    try { origin = new URL(url).origin; } catch { return false; }
    if (!/^https?:/.test(origin)) return false;
    const sites = await all();
    return sites[origin]?.on === true && await granted(origin);
  }
  // Gives back the permission of `origin`, unless another site that is on shares its pattern
  // (the same host and scheme on another port: a permission is per scheme and host). Whether it
  // was removed.
  async function release(origin) {
    const own = pattern(origin);
    const sites = await all();
    if (Object.entries(sites).some(([o, s]) => o !== origin && s?.on === true && pattern(o) === own)) return false;
    try { return await chrome.permissions.remove({origins: [own]}); } catch { return false; }
  }
  // The content script's matches: every site that is on and still has its permission. A
  // permission the user removed in the browser turns the site off, and a site that is off is
  // forgotten (`remove`).
  async function sync() {
    const sites = await all();
    const matches = [];
    let changed = false;
    for (const [origin, s] of Object.entries(sites)) {
      if (s?.on === true && await granted(origin)) matches.push(pattern(origin));
      else { delete sites[origin]; changed = true; }
    }
    if (changed) await chrome.storage.local.set({sites});
    const existing = await chrome.scripting.getRegisteredContentScripts({ids: [ID]});
    const unique = [...new Set(matches)];
    if (!unique.length) {
      if (existing.length) await chrome.scripting.unregisterContentScripts({ids: [ID]});
      return [];
    }
    const script = {id: ID, matches: unique, excludeMatches: EXCLUDE, js: FILES, runAt: 'document_idle',
      allFrames: true, persistAcrossSessions: true};
    // Registered meanwhile by another context, or gone: the other call does it.
    try {
      if (existing.length) await chrome.scripting.updateContentScripts([script]);
      else await chrome.scripting.registerContentScripts([script]);
    } catch {
      if (existing.length) await chrome.scripting.registerContentScripts([script]);
      else await chrome.scripting.updateContentScripts([script]);
    }
    return unique;
  }
  // The popup and shortcut act on one video in one document of the tab.
  const largest = reports => reports.filter(r => r.video).sort((a, b) =>
    b.video.width * b.video.height - a.video.width * a.video.height || a.frameId - b.frameId)[0];
  function toggleCompare(tabId, documentId) {
    return chrome.scripting.executeScript({target: {tabId, documentIds: [documentId]},
      func: () => globalThis.LuxAcrisProcessing?.toggleCompare()}).catch(() => {});
  }
  return {largest, toggleCompare, ID, FILES, STAGE_FILES, EXCLUDE, pattern, all, set, remove, granted, allowed, release, sync};
})();
