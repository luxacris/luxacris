// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
globalThis.showProcessing = async function (tab, page, host, $) {
  const L = LuxAcrisLogic, S = LuxAcrisSites;
  for (const stage of L.STAGES) {
    const select = $(stage);
    for (const [value, label] of Object.entries(L.CHOICES[stage])) select.add(new Option(label, value));
  }
  for (const [value, label] of Object.entries(L.GPU_FIT)) $('gpuFit').add(new Option(label, value));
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
  // What the last shot gave: its files, or why it failed.
  let shotNote = '';
  const viewOf = (site, note = '') => ({site, s: L.settings(stored, site), note});
  function show(v) {
    view = v;
    $('power').setAttribute('aria-checked', String(v.s.on));
    $('controls').hidden = !v.s.on;
    for (const stage of L.STAGES) $(stage).value = v.s[stage];
    for (const key of ['brightness', 'contrast', 'saturation']) $(key).value = v.s[key];
    $('expand').checked = v.s.expand;
    $('gpuFit').value = v.s.gpuFit;
    $('sites').value = v.site;
    status();
  }
  function status() {
    const text = $('status');
    for (const stage of [...L.STAGES, 'levels', 'gpuFit']) $(`${stage}-state`).textContent = '';
    const own = seen.filter(r => r.site === view.site), best = videoFor(own);
    const v = best?.video;
    // The Auto choice says what Auto picks for the video shown (its fixed label while none is shown).
    for (const stage of L.STAGES) {
      const auto = [...$(stage).options].find(o => o.value === 'auto');
      if (auto) auto.text = L.autoLabel(stage, v?.auto?.[stage]);
    }
    view.documentId = best?.documentId;
    $('compare').setAttribute('aria-checked', String(view.s.on && !!v?.compare));
    $('compare').disabled = !view.s.on || !v?.canCompare;
    // The players' shots, while the page shows the processed picture or, under Compare original, its own with the
    // processed one held (the report's `shown`); in a private window they are off and say why.
    const privateOff = tab.incognito ? L.shotsPrivate(/ Edg\//.test(navigator.userAgent)) : '';
    for (const id of ['shot', 'pair']) $(id).disabled = !!privateOff || !v?.shown;
    $('shot-state').textContent = privateOff || shotNote;
    $('shot-state').hidden = !$('shot-state').textContent;
    // Playback info, refreshed with each poll.
    const lines = best ? L.infoLines(best, v) : [];
    $('info').textContent = lines.join('\n');
    $('info').hidden = $('info-title').hidden = !lines.length;
    if (!view.s.on) { text.textContent = view.note || 'Off'; return; }
    if (!best) {
      text.textContent = own.length ? 'No video on this page yet.' : view.site === page ? 'Reload the page to start.'
        : here.includes(view.site) ? 'Reload the page to start. A frame that has moved on to another site follows that site.'
        : 'No frame of this site is on this page now.';
      return;
    }
    text.textContent = v.status || (v.width ? `${v.width}×${v.height}${v.fps ? ` · ${v.fps} fps` : ''}` : '');
    for (const [stage, state] of Object.entries(v.stages)) $(`${stage}-state`).textContent = state;
    $('gpuFit-state').textContent = v.fit || '';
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
  $('gpuFit').addEventListener('change', () => change({gpuFit: $('gpuFit').value}));
  $('sites').addEventListener('change', () => { chosen = true; show(viewOf($('sites').value)); });
  // A shot of the view's video, each file named as the players name theirs (L.shotName: the title and address of the
  // document shot) and handed to the browser's downloads from here: no permission is asked, and the browser puts the
  // files where it puts downloads (or does not, which the popup cannot see).
  async function shoot(pair) {
    const [run] = await chrome.scripting.executeScript({target: {tabId: tab.id, documentIds: [view.documentId]},
      args: [pair], func: pair => globalThis.LuxAcrisProcessing?.shot(pair)}).catch(() => []);
    const r = run?.result;
    if (r?.processed || r?.original) {
      const files = pair ? [[r.original, ' original'], [r.processed, ' processed']] : [[r.processed || r.original, '']];
      for (const [bytes, kind] of files) {
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([bytes], {type: 'image/png'}));
        link.download = L.shotName(r.title, r.url, r.time, kind);
        link.click();
      }
      const base = L.shotName(r.title, r.url, r.time).slice(0, -'.png'.length);
      shotNote = pair ? `Screenshots handed to the browser's downloads · ${base} original and processed`
        : `Screenshot handed to the browser's downloads · ${base}.png`;
    } else shotNote = r?.error || L.shotFailed(null, pair);
    status();
  }
  $('shot').addEventListener('click', () => shoot(false));
  $('pair').addEventListener('click', () => shoot(true));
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
    here = [...new Set([page, ...frames, ...docs.map(d => d.site)])].filter(site => !LuxAcris.excluded(site));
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
};
