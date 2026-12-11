// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// The extension's offscreen document (processing/read.js): it passes the worker's reads of another site's style sheet
// to the sandboxed page in its frame (processing/sandbox.js), whose origin is opaque, and their answers back.
const frame = document.querySelector('iframe'), waiting = new Map();
const loaded = new Promise(resolve => frame.addEventListener('load', resolve, {once: true}));
let next = 0;
addEventListener('message', event => {
  if (event.source !== frame.contentWindow) return;
  waiting.get(event.data.id)?.(event.data.answer);
  waiting.delete(event.data.id);
});
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message?.type !== 'processing-offscreen-read' || sender.id !== chrome.runtime.id || sender.tab) return;
  loaded.then(() => {
    const id = ++next;
    waiting.set(id, reply);
    frame.contentWindow.postMessage({id, url: message.url}, '*');
  });
  return true;
});
