// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// Firefox has no extension service worker: its manifest loads these as background scripts before this one
// (scripts/build_firefox_extension.py reads them from this line).
if (typeof importScripts === "function") importScripts("shared.js", "processing/logic.js", "processing/sites.js");

const HOST = "com.luxacris.player";
let port = null;
let serial = 0;
const pending = new Map();
let chain = Promise.resolve();
const windowTokens = new Map();

// Opt-in (Quality > Use my browser sign-in): the youtube.com cookies of the
// tab's own cookie store (so a private window stays private), for yt-dlp in
// the local player. Nothing is sent while the option is off. Chrome returns a
// cookie only with host permission for its domain: the account cookies live on
// .youtube.com, which needs https://youtube.com/* in the manifest. The cookies permission is
// optional: the popup asks for it in the user's click (a content script cannot ask), and the
// switch stays off, saying so, until it is given. Turning the sign-in off in the last kind of
// window that had it on gives the permission back.
// The host reads a native message of at most 64 KiB: the cookies get 48 KiB of it (at most
// 100 of them), the account's own first.
const COOKIE_BUDGET=48*1024;
const ACCOUNT_COOKIE=/SID|LOGIN_INFO/;
async function youtubeCookies(tab) {
  const stores=await chrome.cookies.getAllCookieStores();
  const store=stores.find(s=>s.tabIds.includes(tab.id));
  if(!store) throw new Error('The tab has no cookie store.');
  const query={url:'https://www.youtube.com/',storeId:store.id};
  let found;
  try { found=await chrome.cookies.getAll(query); }
  catch(error) {
    // Firefox with first-party isolation on asks which first party: YouTube's own pages'.
    if(LuxAcris.inPage) throw error;
    found=await chrome.cookies.getAll({...query,firstPartyDomain:'youtube.com'});
  }
  const cookies=found
    .map(c=>({name:c.name,value:c.value,domain:c.domain,path:c.path,secure:c.secure,
      expires:c.session||!c.expirationDate?0:Math.floor(c.expirationDate)}));
  const ordered=[...cookies.filter(c=>ACCOUNT_COOKIE.test(c.name)),...cookies.filter(c=>!ACCOUNT_COOKIE.test(c.name))];
  const kept=[];
  let size=2;
  for(const cookie of ordered) {
    // Its size in UTF-8, counting every character past ASCII as 3 bytes.
    const bytes=JSON.stringify(cookie).replace(/[^\x00-\x7f]/g,'...').length+1;
    if(kept.length<100 && size+bytes<=COOKIE_BUDGET) {kept.push(cookie);size+=bytes;}
  }
  return cookies.filter(c=>kept.includes(c));
}
const SIGNED_IN=['SAPISID','__Secure-1PAPISID','__Secure-3PAPISID'];
// Incognito shares storage.local with normal windows; it keeps its own opt-in.
const signInKey=tab=>tab?.incognito ? 'signInIncognito' : 'signIn';
const SIGN_IN_KEYS=['signIn','signInIncognito'];
const COOKIES={permissions:['cookies']};
const NOT_ALLOWED="Allow the browser sign-in first, in this extension's menu (its button in the toolbar).";
async function cookiesAllowed() {
  try { return !!chrome.cookies && await chrome.permissions.contains(COOKIES); } catch { return false; }
}
const permissionIssue={value:'Permission needed',tip:NOT_ALLOWED,disabled:true};
const accountIssue={value:'No account cookies received',
  tip:'The browser supplied no YouTube account cookies. Sign in to YouTube in this browser if needed and try again.'};
const unusedIssue={value:'Sign-in unavailable',tip:'The desktop player could not use your browser sign-in.'};
// The reason only the browser can supply for the current video. Consent lives in storage.
let browserIssue=null;
const stillInUse={value:'Still in use',tip:'The desktop player is still using a browser sign-in. Turn the switch off again or close the desktop player.'};
async function signinView(reply, wanted) {
  const allowed=await cookiesAllowed();
  if(reply.signedIn) browserIssue=null;
  if(reply.signedIn && (!wanted || !allowed)) reply.signinIssue=stillInUse;
  else if(!wanted && !reply.ok && reply.signedIn===undefined) reply.signinIssue={value:'Request failed',tip:reply.error};
  else if(!allowed) reply.signinIssue=permissionIssue;
  else if(reply.signinError) reply.signinIssue={value:'File not written',tip:reply.signinError};
  else reply.signinIssue=(browserIssue===permissionIssue ? null : browserIssue) ||
    (wanted && !reply.signedIn && !reply.loading ? unusedIssue : null);
  return reply;
}
async function requestSignin(tab, request, wanted) {
  const opening=request.action==='open';
  let account=null, issue=null;
  if(wanted && !opening && !await cookiesAllowed()) issue=permissionIssue;
  else if(wanted) {
    try {
      const cookies=await youtubeCookies(tab);
      if(cookies.some(c=>SIGNED_IN.includes(c.name))) account=cookies;
      else issue=accountIssue;
    } catch {issue={value:'Cookies unavailable',tip:'The browser could not read the YouTube sign-in for this tab. Try again.'};}
  }
  const reply=issue && !opening ? {ok:false,error:issue.tip} :
    await native({...request,[opening?'cookies':'value']:account});
  // A refused open does not replace the video the other tab still owns.
  if(!opening || reply.ok) browserIssue=issue || (wanted && !reply.ok && !reply.signinError
    ? {value:'Request failed',tip:reply.error} : null);
  if(!opening && wanted && reply.ok && reply.signedIn===false && !reply.signinError) browserIssue=unusedIssue;
  return reply;
}
// The opt-in of a tab, kept only while the permission is there.
async function signInOn(tab) {
  const key=signInKey(tab);
  if(!(await chrome.storage.local.get(key))[key]) return false;
  if(await cookiesAllowed()) return true;
  await chrome.storage.local.set({[key]:false});
  return false;
}
// Off in every kind of window: the extension gives the cookies permission back.
async function releaseCookies() {
  const stored=await chrome.storage.local.get(SIGN_IN_KEYS);
  if(SIGN_IN_KEYS.some(k=>stored[k])) return;
  try { await chrome.permissions.remove(COOKIES); } catch {}
}

function native(message) {
  return new Promise((resolve) => {
    let requestId;
    try {
      if (!port) {
        const connection = chrome.runtime.connectNative(HOST);
        port = connection;
        connection.onMessage.addListener(response => {
          const entry = pending.get(response.requestId);
          if (entry) {
            clearTimeout(entry.timer);
            pending.delete(response.requestId);
            entry.resolve(response);
          }
        });
        connection.onDisconnect.addListener(() => {
          const detail = chrome.runtime.lastError?.message || "Native player connection closed.";
          if (port === connection) port = null;
          for (const [id,entry] of pending) {
            if(entry.connection!==connection) continue;
            clearTimeout(entry.timer);
            entry.resolve({ok: false, error: detail + " If it keeps happening, run the Lux Acris installer again and choose this browser's connection (or, from a source checkout, run install-browser.ps1)."});
            pending.delete(id);
          }
        });
      }
      requestId = ++serial;
      const connection=port;
      const timer = setTimeout(() => {
        pending.delete(requestId);
        resolve({ok: false, error: "The desktop player did not respond. Try opening it, then reconnect."});
        if(port===connection) port=null;
        connection.disconnect();
      }, 15000);
      pending.set(requestId, {resolve, timer, connection});
      port.postMessage({...message, requestId});
    } catch (error) {
      const entry=pending.get(requestId);
      if(entry){clearTimeout(entry.timer);pending.delete(requestId);}
      const connection=port;port=null;
      try {connection?.disconnect();} catch {}
      resolve({ok: false, error: error.message});
    }
  });
}

// The revisions of the metadata and menu the page holds (only whole numbers pass): the host
// leaves those fields out of its reply.
function revisions(message) {
  const held={};
  for(const key of ['metaRevision','menuRevision'])
    if(Number.isInteger(message[key]) && message[key]>=0 && message[key]<2**31) held[key]=message[key];
  return held;
}
// The address of the page that sent a message. A content script's sender.url stays at the address
// its page had when the script started (Chromium) or first sent a message (Firefox), and YouTube moves
// between videos in that one document (history.pushState): its tab's address is the current one. Only
// a top frame gets here (trustedTab).
function pageUrl(sender) {
  return typeof sender.tab?.url === 'string' ? sender.tab.url : sender.url;
}
function trustedTab(sender) {
  if (!sender.tab || sender.frameId !== 0) return false;
  try {
    const url = new URL(pageUrl(sender));
    return url.protocol === "https:" && ["www.youtube.com", "m.youtube.com"].includes(url.hostname);
  } catch { return false; }
}

function closeNative() {
  if(pending.size) return;
  const connection=port;port=null;
  try { connection?.disconnect(); } catch {}
}

async function handle(message, sender) {
  if (!trustedTab(sender)) return {ok: false, error: "Only a YouTube tab can control the desktop player."};
  const tabId = sender.tab.id;
  const stored = await chrome.storage.session.get(['ownerTab','ownerVideo','preferredMode']);
  const {ownerTab = null,ownerVideo = null} = stored;
  // In Firefox In the page stays off (LuxAcris.inPage): the video plays in a detached window.
  const preferredMode = LuxAcris.inPage ? stored.preferredMode || 'attached' : 'detached';
  if (message.type === "session") return {ok: true, active: ownerTab === tabId, mode:preferredMode};
  if(['preference','mode'].includes(message.type) && message.value==='attached' && !LuxAcris.inPage)
    return {ok:false,error:LuxAcris.IN_PAGE_OFF};
  if(message.type==='preference' && ['attached','detached'].includes(message.value)) {
    await chrome.storage.session.set({preferredMode:message.value});
    return {ok:true};
  }
  if (message.type === "connect") {
    const video = LuxAcris.videoId(message.url);
    if (!video || video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    const running=await native({action:'status'});
    if(running.ok && running.protocol!==7)
      return {ok:false,error:'Restart the desktop player to finish this update, then enable the switch again.'};
    const wanted=await signInOn(sender.tab);
    // The page's volume and mute only when the switch sent them (a video that follows sends none).
    const sound = {...(Number.isFinite(message.volume) ? {volume: Math.min(100, Math.max(0, message.volume))} : {}),
      ...(typeof message.muted === "boolean" ? {muted: message.muted} : {})};
    const response = await requestSignin(sender.tab,{action: "open", url: message.url, position: message.position, speed: message.speed, paused: message.paused,mode:preferredMode,language:message.language || 'en',
      ...sound},wanted);
    if (response.ok) {
      await chrome.storage.session.set({ownerTab: tabId,ownerVideo:video});
      if (ownerTab !== null && ownerTab !== tabId) {
        chrome.tabs.sendMessage(ownerTab, {type: "released"}).catch(() => {});
      }
    }
    return response.ok ? signinView(response,wanted) : response;
  }
  if (ownerTab !== tabId) return {ok: false, released: true, error: "Another tab is playing in the desktop player. Turn on the switch to play this video there."};
  if(message.type==='overlay') {
    let value={visible:false};
    try {
      const tab=await chrome.tabs.get(tabId);
      const window=await chrome.windows.get(tab.windowId);
      if(tab.active && window.state!=='minimized' && LuxAcris.videoId(tab.url)===ownerVideo) {
        if(!windowTokens.has(tab.windowId)) windowTokens.set(tab.windowId,crypto.randomUUID());
        // These fields come from the extension, never from the page.
        value={...message.value,windowToken:windowTokens.get(tab.windowId),focused:!!window.focused};
      }
    } catch {}
    return native({action:'overlay',video:ownerVideo,value});
  }
  if (message.type === "disconnect") {
    const state = await native({action: "release", video: ownerVideo || LuxAcris.videoId(pageUrl(sender))});
    await chrome.storage.session.remove(['ownerTab','ownerVideo']);
    closeNative();
    return state;
  }
  if (message.type === "status") {
    const request={action: "status", ...revisions(message)};
    const state = await native(request);
    if(state.ok && state.error && state.video===(ownerVideo || LuxAcris.videoId(pageUrl(sender))))
      await native({action:'release',video:state.video});
    if (!state.ok || state.error) {await chrome.storage.session.remove(['ownerTab','ownerVideo']);closeNative();return state;}
    const key=signInKey(sender.tab);
    return signinView(state,!!(await chrome.storage.local.get(key))[key]);
  }
  if (message.type === "signin") {
    if (message.video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    const key=signInKey(sender.tab);
    // Off takes effect at once; on is kept only once the player accepted it.
    if(message.value!==true) await chrome.storage.local.set({[key]:false});
    const response=await requestSignin(sender.tab,{action:'signin',video:message.video,...revisions(message)},message.value===true);
    if(message.value===true && response.ok) await chrome.storage.local.set({[key]:true});
    if(message.value!==true) await releaseCookies();
    return signinView(response,message.value===true);
  }
  if (["pause", "seek", "speed", "picture", "quality", "subtitle", "volume", "mute", "compare", "fullscreen", "mode",
       "subtitleDelay", "info", "display", "key", "preset", "page"].includes(message.type)) {
    if (message.video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    const response=await native({action: message.type, video: message.video, value: message.value, ...revisions(message)});
    if(response.ok && message.type==='mode') await chrome.storage.session.set({preferredMode:message.value});
    return response;
  }
  return {ok: false, error: "Unknown extension request."};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (typeof message?.type === 'string' && message.type.startsWith('processing-')) {
    processingMessage(message, sender).then(reply, () => reply({ok: false}));
    return true;
  }
  // Serialize ownership changes, including simultaneous requests from two tabs.
  chain = chain.then(() => handle(message, sender)).catch(error => ({ok: false, error: error.message}));
  chain.then(reply);
  return true;
});
chrome.tabs.onRemoved.addListener(tabId => {
  chain = chain.then(async () => {
    const {ownerTab,ownerVideo} = await chrome.storage.session.get(['ownerTab','ownerVideo']);
    if (ownerTab === tabId) {
      const state=await native({action:'status'});
      if(state.ok && state.mode==='attached' && state.video===ownerVideo)
        await native({action:'release',video:ownerVideo});
      await chrome.storage.session.remove(['ownerTab','ownerVideo']);
      closeNative();
    }
  }).catch(() => {});
});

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
// The browser's shortcut uses the same default video as the popup, in the tab where the key was used.
chrome.commands?.onCommand.addListener(async (command, tab) => {
  if (command !== 'compare-original' || LuxAcrisLogic.excluded(tab?.url)) return;
  const docs = await chrome.scripting.executeScript({target: {tabId: tab.id, allFrames: true},
    func: () => globalThis.LuxAcrisProcessing?.report().video || null}).catch(() => []);
  const best = LuxAcrisSites.largest(docs.map(({frameId, documentId, result}) => ({frameId, documentId, video: result})));
  if (best) await LuxAcrisSites.toggleCompare(tab.id, best.documentId);
});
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
    await LuxAcrisSites.set(asked.site, {on: true});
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
// A content script asks for a stage's script in its own frame; the popup's switch turns a site on or off.
async function processingMessage(message, sender) {
  if (sender.id !== chrome.runtime.id) return {ok: false};
  if (message.type === 'processing-stage') {
    const file = LuxAcrisSites.STAGE_FILES[message.stage];
    // Into the document that asked (not whatever the frame shows by the time it runs). Firefox names no
    // document: there, into the frame that asked. A stage's script runs nothing by itself (it defines its stage
    // for the processing content script of its document), so one that lands in a page the frame went on to
    // shows nothing.
    const target = !sender.tab ? null
      : typeof sender.documentId === 'string' ? {tabId: sender.tab.id, documentIds: [sender.documentId]}
      : !LuxAcris.inPage && Number.isInteger(sender.frameId) ? {tabId: sender.tab.id, frameIds: [sender.frameId]}
      : null;
    if (!file || !target || !(await LuxAcrisSites.allowed(sender.url))) return {ok: false};
    await chrome.scripting.executeScript({target, files: [file]});
    return {ok: true};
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
// The extension installed or updated: a cookies permission no sign-in uses is given back (a build that
// asked for it at install leaves it granted). A browser update keeps it: the user may just have allowed it.
chrome.runtime.onInstalled?.addListener(details => {
  syncSites();
  if(['install','update'].includes(details?.reason)) chain = chain.then(releaseCookies).catch(() => {});
});
chrome.runtime.onStartup?.addListener(() => syncSites());
chrome.permissions?.onAdded?.addListener(change => {
  turnOn();
  syncSites(change.origins || []);
});
chrome.permissions?.onRemoved?.addListener(change => {
  // The cookies permission taken back (in the popup or the browser's settings): the sign-in is off, and
  // the player drops it for the video it plays, as when it is turned off in the page.
  // (Turned off in the page, both opt-ins were off already and the player was told.)
  if(change?.permissions?.includes('cookies')) chain = chain.then(async () => {
    const stored=await chrome.storage.local.get(SIGN_IN_KEYS);
    if(!SIGN_IN_KEYS.some(k=>stored[k])) return;
    await chrome.storage.local.set({signIn:false,signInIncognito:false});
    const {ownerTab=null,ownerVideo=null}=await chrome.storage.session.get(['ownerTab','ownerVideo']);
    if(ownerTab!==null && ownerVideo) await native({action:'signin',video:ownerVideo,value:null});
  }).catch(() => {});
  syncSites();
});
