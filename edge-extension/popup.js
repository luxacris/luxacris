// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// The popup: the default playback location of YouTube videos, and Picture processing on the
// current tab's site.
const locationChoice=document.querySelector('#location');
if(!LuxAcris.inPage) {
  // Firefox: In the page stays off and says why; videos play in a detached window.
  locationChoice.querySelector('option[value="attached"]').disabled=true;
  locationChoice.value='detached';
  const off=document.querySelector('#location-off');
  off.textContent=LuxAcris.IN_PAGE_OFF;off.hidden=false;
  document.querySelector('#location-help').hidden=true;
} else {
  chrome.storage.session.get('preferredMode').then(({preferredMode='attached'})=>locationChoice.value=preferredMode);
}
locationChoice.addEventListener('change',()=>chrome.storage.session.set({preferredMode:locationChoice.value}));

// The browser sign-in's permission: the cookies permission is optional, and only an extension page
// can ask for it, in the user's click. Use my browser sign-in in a video's Quality menu needs it;
// taking it back turns that switch off too, and the player drops the sign-in (background.js, when the
// permission is removed).
(() => {
  const COOKIES = {permissions: ['cookies']};
  const button = document.querySelector('#signin'), state = document.querySelector('#signin-state');
  const TEXT = {
    on: "Allowed. Use my browser sign-in (a video's Quality menu) can share this browser's YouTube sign-in " +
      'with the desktop player.',
    off: "Use my browser sign-in (a video's Quality menu) needs this: it shares this browser's YouTube sign-in " +
      'with the desktop player. Allowing it gives this extension access to the YouTube cookies.',
    refused: 'Not allowed: Use my browser sign-in stays off.',
  };
  function show(allowed, text) {
    button.setAttribute('aria-checked', String(allowed));
    state.textContent = text || TEXT[allowed ? 'on' : 'off'];
  }
  const allowed = () => chrome.permissions.contains(COOKIES).catch(() => false);
  allowed().then(a => show(a));
  button.addEventListener('click', () => {
    if (button.getAttribute('aria-checked') === 'true') {
      chrome.permissions.remove(COOKIES).catch(() => {}).then(allowed).then(a => show(a));
      return;
    }
    // The request must come first, inside the click.
    chrome.permissions.request(COOKIES).catch(() => false)
      .then(granted => show(!!granted, granted ? '' : TEXT.refused));
  });
})();

// Picture processing on the current tab's site (docs/dev/browser-processing.md).
(async () => {
  const L = LuxAcrisLogic, S = LuxAcrisSites;
  const $ = id => document.getElementById(id);
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  const why = L.excluded(tab?.url || '');
  if (why) {
    $('elsewhere').hidden = false;
    $('elsewhere').textContent = why === 'youtube'
      ? 'YouTube videos play in the desktop player with the full picture chain.'
      : 'Open a page with a video to process its picture.';
    return;
  }
  const origin = new URL(tab.url).origin;
  $('site').hidden = false;
  $('host').textContent = new URL(tab.url).host;
  if (!LuxAcris.processing) {
    // Firefox: the processing stays off and says why; no site access is asked for.
    $('power').disabled = true;
    $('status').textContent = LuxAcris.PROCESSING_OFF;
    return;
  }
  for (const stage of L.STAGES) {
    const select = $(stage);
    for (const [value, label] of Object.entries(L.CHOICES[stage])) select.add(new Option(label, value));
  }
  let current = L.settings(await S.all(), origin);
  let notice = '';
  function show(s) {
    current = s;
    $('power').setAttribute('aria-checked', String(s.on));
    $('controls').hidden = !s.on;
    for (const stage of L.STAGES) $(stage).value = s[stage];
    for (const key of ['brightness', 'contrast', 'saturation']) $(key).value = s[key];
    $('expand').checked = s.expand;
  }
  show(current);
  async function change(values) {
    show(L.settings({[origin]: await S.set(origin, values)}, origin));
    poll();
  }
  // Off forgets the site and its settings (sites.js): turned on again, it starts from the defaults.
  async function forget() {
    await S.remove(origin);
    show(L.settings({}, origin));
    poll();
  }
  // The service worker registers the content script and starts it in the tab (once, also when a
  // new permission did): it alone registers, so the two never race.
  async function start() {
    try { await chrome.runtime.sendMessage({type: 'processing-start', tabId: tab.id}); } catch {}
  }
  async function resync() {
    try { await chrome.runtime.sendMessage({type: 'processing-sync'}); } catch {}
  }
  $('power').addEventListener('click', () => {
    if (current.on) {
      // Off gives the site's access back too (unless another port of the host is on); turning it
      // on asks again.
      return forget().then(() => S.release(origin)).then(resync);
    }
    // The permission request must come first, inside the click.
    const asked = chrome.permissions.request({origins: [S.pattern(origin)]});
    S.set(origin, {on: true}).then(() => asked).then(async granted => {
      if (!granted) {
        notice = 'Allow access to this site to process its video.';
        await forget();
        return;
      }
      notice = '';
      await start();
    }).catch(() => {}).then(async () => {
      // What storage says, whatever happened on the way.
      show(L.settings(await S.all(), origin));
      poll();
    });
  });
  for (const stage of L.STAGES) $(stage).addEventListener('change', () => change({[stage]: $(stage).value}));
  for (const key of ['brightness', 'contrast', 'saturation'])
    $(key).addEventListener('change', () => change({[key]: Number($(key).value)}));
  $('expand').addEventListener('change', () => change({expand: $('expand').checked}));
  // Every site's GPU timings are made again (a timing taken while the GPU was busy).
  $('retime').addEventListener('click', async () => {
    await chrome.storage.local.set({gates: {}});
    poll();
  });

  // What the page's frames report: the one with the largest video speaks for the tab.
  async function poll() {
    let reports = [];
    try {
      reports = (await chrome.scripting.executeScript({target: {tabId: tab.id, allFrames: true},
        func: () => globalThis.LuxAcrisProcessing?.report() || null})).map(r => r.result).filter(Boolean);
    } catch {}
    const best = reports.filter(r => r.video).sort((a, b) =>
      b.video.width * b.video.height - a.video.width * a.video.height)[0];
    const text = $('status');
    for (const stage of [...L.STAGES, 'levels']) $(`${stage}-state`).textContent = '';
    if (!current.on) { text.textContent = notice || 'Off'; return; }
    if (!best) {
      const frame = reports.flatMap(r => Array.isArray(r.embedded) ? r.embedded : [])[0];
      text.textContent = frame ? `The video plays in a frame from ${frame}: it is processed only where processing is on for that site.`
        : reports.length ? 'No video on this page yet.' : 'Reload the page to start.';
      return;
    }
    const v = best.video;
    text.textContent = v.status || (v.width ? `${v.width}×${v.height}${v.fps ? ` · ${v.fps} fps` : ''}` : '');
    for (const [stage, state] of Object.entries(v.stages)) $(`${stage}-state`).textContent = state;
    if (!Object.keys(v.stages).length && !v.status) text.textContent += ' · nothing chosen';
  }
  poll();
  setInterval(poll, 1000);
})();
