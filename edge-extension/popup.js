// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// The popup: the default playback location of YouTube videos, the desktop player's output device, and Picture
// processing on a site of the current tab.
const locationChoice=document.querySelector('#location');
// Where In the page cannot run in this browser (shared.js, inPageOff, as the last switch-on found): Detached window, which
// plays, and In the page greyed with the reason; the viewer's default stays for when it can.
chrome.storage.session.get(['preferredMode','inPageOff']).then(({preferredMode='attached',inPageOff})=>{
  locationChoice.value=inPageOff ? 'detached' : preferredMode;
  locationChoice.querySelector('option[value="attached"]').disabled=!!inPageOff;
  const off=document.querySelector('#location-off');
  off.textContent=inPageOff?.tip || '';off.hidden=!inPageOff;
});
locationChoice.addEventListener('change',()=>chrome.storage.session.set({preferredMode:locationChoice.value}));

// The desktop player's Output device (one setting for both players), as its own window lists it: here, where YouTube's
// page cannot read the names (background.js, outputDevice), while the menu shows.
(() => {
  const list=document.querySelector('#device'), state=document.querySelector('#device-state');
  const ask=message=>chrome.runtime.sendMessage(message).catch(()=>null);
  function show(reply) {
    const rows=reply?.ok ? reply.rows : null;
    list.disabled=!rows;state.hidden=!!rows;
    state.textContent=rows ? '' : reply?.error || 'Player disconnected.';
    if(!rows) return;
    // Each device keeps its radio across replies, in its place: the keyboard's focus stays on the one picked.
    const kept=new Map([...list.querySelectorAll('label')].map(label=>[label.firstChild.value,label]));
    for(const row of rows) {
      const label=kept.get(row.change.device) || list.appendChild(radio(row.change.device));
      kept.delete(row.change.device);
      label.firstChild.checked=row.checked;
      label.lastChild.textContent=row.value ? `${row.title} · ${row.value}` : row.title;
    }
    for(const gone of kept.values()) gone.remove();
  }
  function radio(device) {
    const label=document.createElement('label'), input=document.createElement('input');
    input.type='radio';input.name='device';input.value=device;
    // A click, the checked device's too: picked again, it reopens the sound where its output did not open.
    input.addEventListener('click',()=>ask({type:'outputDevice',value:device}).then(show));
    label.append(input,'');
    return label;
  }
  ask({type:'outputDevice'}).then(show);
})();

// The browser sign-in's permission: the cookies permission is optional, and only an extension page
// can ask for it, in the user's click. Use my browser sign-in in a video's Quality menu needs it;
// taking it back turns that switch off too, and the player drops the sign-in (background.js, when the
// permission is removed).
(() => {
  const COOKIES = LuxAcris.signInGrant;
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
  if (LuxAcris.capabilities.privateSignIn) allowed().then(a => show(a));
  else {
    button.disabled = true;
    chrome.tabs.query({active: true, currentWindow: true}).then(([tab]) => {
      if (LuxAcris.privateSignInOff(tab)) return show(false, LuxAcris.PRIVATE_SIGN_IN_OFF);
      button.disabled = false;
      allowed().then(a => show(a));
    });
  }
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
  if (LuxAcris.processing) chrome.runtime.sendMessage({type: 'processing-open'}).catch(() => {});
  const $ = id => document.getElementById(id);
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  const why = LuxAcris.excluded(tab?.url || '');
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
  for (const file of LuxAcrisPackages.processing.popup) {
    await new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.onload = resolve;
      script.onerror = reject;
      script.src = chrome.runtime.getURL(file);
      document.head.appendChild(script);
    });
  }
  await showProcessing(tab, page, host, $);
})();
