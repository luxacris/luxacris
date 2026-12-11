// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// Another site's style sheet, read again for a processed page's subtitles (processing/content.js, readAgain) from an
// opaque origin: the sandboxed page (processing/sandbox.html) in the extension's offscreen document
// (processing/offscreen.html) asks for it with `Origin: null`, no Referer and no cookie, nothing of the page or of the
// extension. `elsewhere(url)` resolves to {ok, status, type, data: its bytes in base64}, or null (no answer, no
// offscreen document in this browser).
globalThis.LuxAcrisRead = (() => {
  let creating = null;
  async function open() {
    if (await chrome.offscreen.hasDocument()) return;
    await (creating ||= chrome.offscreen.createDocument({url: 'processing/offscreen.html', reasons: ['IFRAME_SCRIPTING'],
      justification: "Reads a site's subtitle style sheet from the extension's sandboxed page, with no origin."})
      .finally(() => { creating = null; }));
  }
  async function elsewhere(url) {
    if (!globalThis.chrome?.offscreen || !/^https?:/.test(url)) return null;
    await open();
    return (await chrome.runtime.sendMessage({type: 'processing-offscreen-read', url})) ?? null;
  }
  return {elsewhere};
})();
