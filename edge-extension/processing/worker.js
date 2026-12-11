// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// Picture processing on other sites (processing/sites.js): the content script follows the sites
// that are on and the permissions the user granted or removed in the browser. A site turned on or off
// and the registration change one step at a time; tabs are started after the step, outside it (a
// document that runs the script already is not started again).
let turns = Promise.resolve();
const inTurn = step => (turns = turns.then(step).catch(() => {}));
// Starts the content script in the documents of a tab whose site is on and allowed and that do not
// run it yet: never in a frame of another site (the page around an embedded player turned on from
// its popup, which that click lets the extension reach), and a second site of the tab starts too.
async function startTab(tabId) {
  const frames = await chrome.scripting.executeScript({target: {tabId, allFrames: true},
    func: () => !globalThis.LuxAcrisProcessing && location.origin}).catch(() => []);
  for (const {documentId, result} of frames)
    if (result && await LuxAcrisSites.allowed(result))
      await chrome.scripting.executeScript({target: {tabId, documentIds: [documentId]}, files: LuxAcrisSites.FILES})
        .catch(() => {});
}
// The switch's click waiting for the browser's answer (`asked`, in storage.session): the browser may
// close the popup while it asks, so its grant's work is the worker's. Its grant (now, where the access
// is held already, or on permissions.onAdded) saves the site on and starts the tab the click was made
// in; the popup's own "no" (`processing-off`), the next popup's open (`processing-open`), another click
// and the end of the browser's session drop it.
async function turnOn() {
  const tabId = await inTurn(async () => {
    const {asked} = await chrome.storage.session.get('asked');
    if (!asked || !await LuxAcrisSites.granted(asked.site)) return null;
    await chrome.storage.session.remove('asked');
    await LuxAcrisSites.enable(asked.site);
    await LuxAcrisSites.sync();
    return asked.tabId;
  });
  if (Number.isInteger(tabId)) await startTab(tabId);
}
async function syncSites(origins) {
  const matches = await inTurn(() => LuxAcrisSites.sync());
  if (!origins?.length || !matches) return;
  // A site just allowed: start in its open tabs.
  const wanted = origins.filter(o => matches.includes(o));
  if (!wanted.length) return;    // an empty url list would match every tab
  for (const tab of await chrome.tabs.query({url: wanted}).catch(() => [])) await startTab(tab.id);
}
// Windows' caption style for the browser session: one reading (luxacris/caption_style.py, through the browser
// connection), kept in memory in the session's storage and given to every processed page that asks; one request at a
// time; asked again after the connection gave no answer (not there, not in time), and read anew in the background once
// each time this worker starts, the kept reading answering meanwhile. The host's own answer, a reading or none on this
// PC (it carries its requestId), is kept: a page asking again gets it.
let captionAsking = null, captionRenewed = false;
function readCaptionStyle(ask) {
  return captionAsking ||= ask().then(async answer => {
    const read = !answer?.requestId ? null : answer.ok && answer.values ? {values: answer.values} : {none: true};
    if (read) await chrome.storage.session.set({captionStyle: read});
    return read;
  }).finally(() => { captionAsking = null; });
}
async function captionReading() {
  const {captionStyle: kept} = await chrome.storage.session.get('captionStyle');
  const read = !kept || !captionRenewed ? readCaptionStyle(captionStyle) : null;
  captionRenewed = true;
  return kept || read;
}
// A content script asks for a stage's script in its own frame; the popup's switch turns a site on or off.
async function processingMessage(message, sender) {
  if (sender.id !== chrome.runtime.id) return {ok: false};
  if (message.type === 'processing-stage') {
    const file = LuxAcrisSites.STAGE_FILES[message.stage];
    const target = sender.tab && typeof sender.documentId === 'string'
      ? {tabId: sender.tab.id, documentIds: [sender.documentId]} : null;
    if (!file || !target || !(await LuxAcrisSites.allowed(sender.url))) return {ok: false};
    await chrome.scripting.executeScript({target, files: [file]});
    return {ok: true};
  }
  // A processed page's subtitles: Windows' caption style (background.js, captionStyle).
  if (message.type === 'processing-captions') {
    if (!sender.tab || !(await LuxAcrisSites.allowed(sender.url))) return {ok: false};
    const read = await captionReading();
    return read?.values ? {ok: true, values: read.values} : {ok: false};
  }
  // A processed page's subtitles: another site's style sheet, read again from an opaque origin (read.js).
  if (message.type === 'processing-read') {
    if (!sender.tab || !(await LuxAcrisSites.allowed(sender.url))) return null;
    return LuxAcrisRead.elsewhere(String(message.url)).catch(() => null);
  }
  // From the popup (no tab): its click, right after the request it made, waits for the answer.
  if (message.type === 'processing-on' && !sender.tab && Number.isInteger(message.tabId)) {
    await inTurn(() => chrome.storage.session.set({asked: {site: message.site, tabId: message.tabId}}));
    await turnOn();
    return {ok: true};
  }
  // The popup opened: a click before it waits no longer.
  if (message.type === 'processing-open' && !sender.tab) {
    await inTurn(() => chrome.storage.session.remove('asked'));
    return {ok: true};
  }
  // Off, or the access not given: the site is forgotten and its access given back (unless another port
  // of the host is on).
  if (message.type === 'processing-off' && !sender.tab) {
    await inTurn(async () => {
      const {asked} = await chrome.storage.session.get('asked');
      if (asked?.site === message.site) await chrome.storage.session.remove('asked');
      await LuxAcrisSites.remove(message.site);
      await LuxAcrisSites.release(message.site);
      await LuxAcrisSites.sync();
    });
    return {ok: true};
  }
  return {ok: false};
}
chrome.runtime.onStartup?.addListener(() => syncSites());
chrome.permissions?.onAdded?.addListener(change => {
  turnOn();
  syncSites(change.origins || []);
});
