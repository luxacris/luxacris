// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// The popup: the default playback location of YouTube videos, and Picture processing on a site
// of the current tab.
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

// Picture processing (docs/dev/browser-processing.md) on one site of the current tab at a time: the
// page's own, or that of a frame in it (an embedded player), whose video follows its own site.
(async () => {
  // A switch's click of an earlier popup waits no longer (background.js, `asked`).
  chrome.runtime.sendMessage({type: 'processing-open'}).catch(() => {});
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
  const page = new URL(tab.url).origin, host = site => new URL(site).host;
  $('site').hidden = false;
  $('host').textContent = host(page);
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
  // A video showing the original gets the return click. Prefer a processed picture to an off reason.
  function videoFor(reports) {
    const videos = reports.filter(r => r.video).sort((a, b) =>
      b.video.width * b.video.height - a.video.width * a.video.height || a.frameId - b.frameId);
    return videos.find(r => r.video.compare) || videos.find(r => r.video.canCompare) || videos[0];
  }
  // One view at a time: a site, its settings and its note, shown together. The person owns it: the
  // list's pick, the switch and a row keep its site; until then the poll follows videoFor, else the page. A click, a row and the browser's answer act on the view they were
  // made in. The settings are storage's, kept current by its changes (the worker turns sites on and off).
  let stored = await S.all(), view, chosen = false, seen = [], here = [page], listed = '';
  const viewOf = (site, note = '') => ({site, s: L.settings(stored, site), note});
  function show(v) {
    view = v;
    $('power').setAttribute('aria-checked', String(v.s.on));
    $('controls').hidden = !v.s.on;
    for (const stage of L.STAGES) $(stage).value = v.s[stage];
    for (const key of ['brightness', 'contrast', 'saturation']) $(key).value = v.s[key];
    $('expand').checked = v.s.expand;
    $('sites').value = v.site;
    status();
  }
  function status() {
    const text = $('status');
    for (const stage of [...L.STAGES, 'levels']) $(`${stage}-state`).textContent = '';
    const own = seen.filter(r => r.site === view.site), best = videoFor(own);
    const v = best?.video;
    view.documentId = best?.documentId;
    $('compare').setAttribute('aria-checked', String(view.s.on && !!v?.compare));
    $('compare').disabled = !view.s.on || !v?.canCompare;
    if (!view.s.on) { text.textContent = view.note || 'Off'; return; }
    if (!best) {
      text.textContent = own.length ? 'No video on this page yet.' : view.site === page ? 'Reload the page to start.'
        : here.includes(view.site) ? 'Reload the page to start. A frame that has moved on to another site follows that site.'
        : 'No frame of this site is on this page now.';
      return;
    }
    text.textContent = v.status || (v.width ? `${v.width}×${v.height}${v.fps ? ` · ${v.fps} fps` : ''}` : '');
    for (const [stage, state] of Object.entries(v.stages)) $(`${stage}-state`).textContent = state;
    if (!Object.keys(v.stages).length && !v.status) text.textContent += ' · nothing chosen';
  }
  show(viewOf(page));
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local' || !changes.sites) return;
    stored = changes.sites.newValue || {};
    show(viewOf(view.site));
  });
  // The service worker turns a site on and starts it in this tab, and turns sites off: it alone
  // registers and starts.
  const worker = (type, site) => chrome.runtime.sendMessage({type, site, tabId: tab.id}).catch(() => {});
  $('power').addEventListener('click', () => {
    const v = view;
    chosen = true;
    if (v.s.on) return worker('processing-off', v.site);
    // The browser asks for the access only inside the click; the worker turns the site on with the
    // browser's yes, also when the browser closes this popup while it asks.
    const asked = chrome.permissions.request({origins: [S.pattern(v.site)]});
    worker('processing-on', v.site);
    asked.catch(() => false).then(granted => {
      if (granted) return;
      if (view.site === v.site) show({...view, note: 'Allow access to this site to process its video.'});
      return worker('processing-off', v.site);
    });
  });
  function endCompare(site) {
    return chrome.scripting.executeScript({target: {tabId: tab.id, allFrames: true}, args: [site],
      func: selected => { if (location.origin === selected) globalThis.LuxAcrisProcessing?.setCompare(false); }
    }).catch(() => {});
  }
  $('compare').addEventListener('click', () => {
    chosen = true;
    const action = $('compare').getAttribute('aria-checked') === 'true' ? endCompare(view.site) :
      chrome.scripting.executeScript({target: {tabId: tab.id, documentIds: [view.documentId]},
        func: () => globalThis.LuxAcrisProcessing?.setCompare(true)}).catch(() => {});
    action.then(poll);
  });
  const change = async values => {
    chosen = true;
    const site = view.site;
    await S.set(site, values);
    await endCompare(site);
    poll();
  };
  for (const stage of L.STAGES) $(stage).addEventListener('change', () => change({[stage]: $(stage).value}));
  for (const key of ['brightness', 'contrast', 'saturation'])
    $(key).addEventListener('change', () => change({[key]: Number($(key).value)}));
  $('expand').addEventListener('change', () => change({expand: $('expand').checked}));
  $('sites').addEventListener('change', () => { chosen = true; show(viewOf($('sites').value)); });
  // Every site's GPU timings are made again (a timing taken while the GPU was busy).
  $('retime').addEventListener('click', async () => {
    await chrome.storage.local.set({gates: {}});
    poll();
  });

  // Once a second, in each document of the tab it can reach (the page, which the toolbar click opens to
  // it, and the frames of a site whose access is held): the document's site, its processing report where
  // processing runs there, and its frames' sites and sizes. Kept here only, while the popup is open.
  async function poll() {
    let docs = [];
    try {
      docs = (await chrome.scripting.executeScript({target: {tabId: tab.id, allFrames: true}, func: () => ({
        site: location.origin, report: globalThis.LuxAcrisProcessing?.report() || null,
        frames: [...document.querySelectorAll('iframe')].map(f => {
          const r = f.getBoundingClientRect();
          try { return [new URL(f.src).origin, r.width * r.height]; } catch { return ['null', 0]; }
        })})})).filter(r => r.result).map(r => ({...r.result, frameId: r.frameId, documentId: r.documentId}));
    } catch {}
    seen = docs.filter(d => d.report).map(d => ({...d.report, site: d.site, frameId: d.frameId, documentId: d.documentId}));
    // The sites it reaches now: the page's, those of other sites' frames of 320×180 or more, the largest
    // frame first, and those of the documents it reads; never YouTube's, nor a document's of no site.
    const frames = docs.flatMap(d => d.frames).filter(([site, area]) => area >= 320 * 180)
      .sort((a, b) => b[1] - a[1]).map(([site]) => site);
    here = [...new Set([page, ...frames, ...docs.map(d => d.site)])].filter(site => !L.excluded(site));
    const next = chosen ? view.site : videoFor(seen)?.site || page;
    const sites = [...new Set([...here, next])];
    if (sites.join() !== listed) {
      listed = sites.join();
      $('sites').replaceChildren(...sites.map(s => new Option(`${host(s)} · ${s === page ? 'this page' : 'embedded'}`, s)));
    }
    for (const id of ['sites', 'sites-note']) $(id).hidden = sites.length < 2;
    $('host').hidden = sites.length > 1;
    if (next !== view.site) show(viewOf(next));
    else { $('sites').value = view.site; status(); }
  }
  poll();
  setInterval(poll, 1000);
})();
