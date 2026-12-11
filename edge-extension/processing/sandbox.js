// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// A sandboxed extension page (the manifest's `sandbox`), its origin opaque: it reads another site's style sheet for
// the offscreen document (processing/offscreen.js) with `Origin: null`, no Referer, no cookie and no redirect followed,
// and answers {ok, status, type, data: its bytes in base64}, or null where no answer came.
addEventListener('message', async event => {
  if (event.source !== parent) return;
  const {id, url} = event.data;
  let answer = null;
  try {
    const response = await fetch(url, {credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error'});
    const bytes = new Uint8Array(await response.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    answer = {ok: response.ok, status: response.status, type: response.headers.get('content-type'), data: btoa(binary)};
  } catch {}
  parent.postMessage({id, answer}, '*');
});
