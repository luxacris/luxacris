// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// Firefox has no extension service worker: its manifest loads these as background scripts before this one
// (scripts/build_firefox_extension.py reads them from this line).
if (typeof importScripts === "function") {
  importScripts("shared.js");
  if (LuxAcris.processing) globalThis.importScripts(...LuxAcrisPackages.processing.worker);
}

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
    if(LuxAcris.browser!=='firefox') throw error;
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
const signInKey=tab=>LuxAcris.privateSignInOff(tab) ? null : tab?.incognito ? 'signInIncognito' : 'signIn';
// Where the extension keeps what it last read of YouTube's caption size for a page (a connect's caption): one for
// each record YouTube keeps, by the page's site in the browser profile, apart for private windows (only while the
// browser runs) and each Firefox container.
const captionRead=(tab,site)=>[tab?.incognito ? chrome.storage.session : chrome.storage.local,
  'captionRead:'+site+(tab?.cookieStoreId ? ':'+tab.cookieStoreId : '')];
const SIGN_IN_KEYS=LuxAcris.capabilities.privateSignIn ? ['signIn','signInIncognito'] : ['signIn'];
const COOKIES=LuxAcris.signInGrant;
const NOT_ALLOWED="Allow the browser sign-in first, in this extension's menu (its button in the toolbar).";
async function cookiesAllowed() {
  try { return !!chrome.cookies && await chrome.permissions.contains(COOKIES); } catch { return false; }
}
const permissionIssue={value:'Permission needed',tip:NOT_ALLOWED,disabled:true};
const privateSignInIssue={value:'Off in private windows',tip:LuxAcris.PRIVATE_SIGN_IN_OFF,disabled:true};
const accountIssue={value:'No account cookies received',
  tip:'The browser supplied no YouTube account cookies. Sign in to YouTube in this browser if needed and try again.'};
const unusedIssue={value:'Sign-in unavailable',tip:'The desktop player could not use your browser sign-in.'};
// The reason only the browser can supply for the current video. Consent lives in storage.
let browserIssue=null;
const stillInUse={value:'Still in use',tip:'The desktop player is still using a browser sign-in. Turn the switch off again or close the desktop player.'};
async function signinView(reply, wanted, tab) {
  if (LuxAcris.privateSignInOff(tab)) return {...reply, signedIn:false, signinIssue:privateSignInIssue};
  const allowed=await cookiesAllowed();
  if(reply.signedIn) browserIssue=null;
  if(reply.signedIn && (!wanted || !allowed)) reply.signinIssue=stillInUse;
  // An Off the player was too busy to answer stays owed and is asked again (settle); any other failure ends it.
  else if(!wanted && !reply.ok && reply.signedIn===undefined)
    reply.signinIssue=reply.busy ? stillInUse : {value:'Request failed',tip:reply.error};
  else if(!allowed) reply.signinIssue=permissionIssue;
  else if(reply.signinError) reply.signinIssue={value:'File not written',tip:reply.signinError};
  else reply.signinIssue=(browserIssue===permissionIssue ? null : browserIssue) ||
    (wanted && !reply.signedIn && !reply.loading ? unusedIssue : null);
  return reply;
}
async function requestSignin(tab, request, wanted) {
  const opening=request.action==='open', key=signInKey(tab);
  // Read before the last consent check: nothing waits between that check and the send.
  const signer=key ? {signer:await signerOf(key)} : {};
  let account=null, issue=null;
  if(wanted && !opening && !await cookiesAllowed()) issue=permissionIssue;
  else if(wanted) {
    try {
      const cookies=await youtubeCookies(tab);
      // The access read again as the cookies leave: taken back meanwhile, none go.
      if(!await cookiesAllowed()) issue=permissionIssue;
      else if(cookies.some(c=>SIGNED_IN.includes(c.name))) account=cookies;
      else issue=accountIssue;
    } catch {issue={value:'Cookies unavailable',tip:'The browser could not read the YouTube sign-in for this tab. Try again.'};}
  }
  const reply=issue && !opening ? {ok:false,error:issue.tip} :
    await native({...request,[opening?'cookies':'value']:account,...signer});
  // A refused open does not replace the video the other tab still owns.
  if(!opening || reply.ok) browserIssue=issue || (wanted && !reply.ok && !reply.signinError
    ? {value:'Request failed',tip:reply.error} : null);
  if(!opening && wanted && reply.ok && reply.signedIn===false && !reply.signinError) browserIssue=unusedIssue;
  return reply;
}
// The opt-in of a tab, kept only while the permission is there.
async function signInOn(tab) {
  const key=signInKey(tab);
  if(!key || !(await chrome.storage.local.get(key))[key]) return false;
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
// Whose sign-in the player holds: a random id for each kind of window of this profile (signInKey), made once and
// sent with each open, click, Off and status. The player keeps it beside the cookie file: an Off or a status of this
// browser reads its own sign-in alone, never another browser's, profile's or kind of window's.
async function signerOf(key) {
  const {signinIds={}}=await chrome.storage.local.get('signinIds');
  if(!signinIds[key]) {
    signinIds[key]=crypto.randomUUID().replace(/-/g,'');
    await chrome.storage.local.set({signinIds});
  }
  return signinIds[key];
}
// The kinds of window (signInKey) whose sign-in the player has not confirmed it stopped using, kept in storage.local
// (the kinds alone) and asked until it answers. `extra`: the choice that goes with it, in the same write.
const ASK_AGAIN='signinOwed';
async function owe(keys,extra={}) {
  const {signinOwed=[]}=await chrome.storage.local.get('signinOwed');
  await chrome.storage.local.set({...extra,signinOwed:[...new Set([...signinOwed,...keys])]});
}
// What the player confirmed ends what was owed for `keys`: an Off of that kind, or an open or a sign-in it took
// (either replaced its file, whosever it was). `extra`: the confirmed choice, in the same write.
async function confirmed(keys,extra={}) {
  const {signinOwed=[]}=await chrome.storage.local.get('signinOwed');
  await chrome.storage.local.set({...extra,signinOwed:signinOwed.filter(k=>!keys.includes(k))});
}
// An Off's answer. One the player's host gave (each carries its request's requestId) ends what was owed for its kind:
// a player of this version confirms it, any other answer (closed, a player from before refusing an Off it cannot
// read) comes where none of this version can take it. Busy excepted: the player is there, and an alarm asks again (it
// wakes a stopped worker; the browser allows one every 30 s at the most). One the worker made itself (the connection
// lost, no answer in 15 s, no host installed) keeps it, asked again at the worker's next start, the next status and a
// session's end, with no alarm: a missing host costs nothing. True where the player is busy.
async function answered(key,reply) {
  if(!('requestId' in reply)) return false;
  if(reply.busy) {await chrome.alarms.create(ASK_AGAIN,{periodInMinutes:0.5});return true;}
  await confirmed([key]);
  return false;
}
// An Off of this browser's sign-in of kind `key`. A player from before reads only an Off that names a video, which
// only the Offs sent to it before carry: the switch's, and the access taken back while a tab plays.
const offRequest=async(key,video)=>({action:'signin',value:null,signer:await signerOf(key),...(video ? {video} : {})});
// Each Off owed asked of the player (at the worker's start, the alarm, a status, a session's end, the access taken
// back while the sign-in is on); the alarm kept only while the player answers Busy.
async function settle(video=null) {
  const {signinOwed=[]}=await chrome.storage.local.get('signinOwed');
  let busy=false;
  for(const key of signinOwed) busy=await answered(key,await native(await offRequest(key,video))) || busy;
  if(!busy) await chrome.alarms.clear(ASK_AGAIN);
  // A connection made only to ask closes again.
  if(signinOwed.length && (await chrome.storage.session.get('ownerTab')).ownerTab==null) closeNative();
}
// The tab's hand-over session ends here: its tab closed or left YouTube, the switch turned off, the player took it
// back or closed. A private window's sign-in, while on, ends with it (turned off, it was asked to end then); an
// ordinary window's lasts until it is turned off or the player closes. What is owed is asked as the session ends.
async function sessionEnded() {
  const {ownerKey=null}=await chrome.storage.session.get('ownerKey');
  await chrome.storage.session.remove(['ownerTab','ownerVideo','playId','ownerKey']);
  if(ownerKey==='signInIncognito' && (await chrome.storage.local.get(ownerKey))[ownerKey]) await owe([ownerKey]);
  await settle();
  closeNative();
}

function native(message) {
  return new Promise((resolve) => {
    let requestId;
    try {
      if (!port) {
        const connection = chrome.runtime.connectNative(HOST);
        port = connection;
        connection.onMessage.addListener(response => {
          if(response.playback && port===connection) {
            const event=response.playback;
            chain.then(async()=>{
              const {ownerTab,ownerVideo,playId}=await chrome.storage.session.get(['ownerTab','ownerVideo','playId']);
              if(playId===event.playId && ownerVideo===event.video && Number.isInteger(ownerTab))
                await chrome.tabs.sendMessage(ownerTab,{type:'playback',...event},{frameId:0});
            }).catch(()=>{});
            return;
          }
          const entry = pending.get(response.requestId);
          if (entry) {
            clearTimeout(entry.timer);
            pending.delete(response.requestId);
            entry.resolve(response);
          }
        });
        // Firefox gives the reason on the port itself, Chromium in runtime.lastError.
        connection.onDisconnect.addListener(closed => {
          const detail = closed?.error?.message || chrome.runtime.lastError?.message || "Native player connection closed.";
          if (port === connection) port = null;
          for (const [id,entry] of pending) {
            if(entry.connection!==connection) continue;
            clearTimeout(entry.timer);
            // A reply the worker makes itself, here and below, carries no requestId: each of the host's does.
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

// The revisions of the metadata, menu and page the page holds (only whole numbers pass): the host
// leaves those fields out of its reply. And the player's page its menu shows (null for none), which the
// reply brings where the revision held is not the player's.
function revisions(message) {
  const held={};
  for(const key of ['metaRevision','menuRevision','pageRevision'])
    if(Number.isInteger(message[key]) && message[key]>=0 && message[key]<2**31) held[key]=message[key];
  if(message.page===null || typeof message.page==='string') held.page=message.page;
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

// Firefox reports audibility for the tab. Only the document can match it to its player.
function tabAudibleFor(tab,video) {
  return !!tab.audible && !!video && LuxAcris.videoId(tab.url)===video;
}
function mediaView(reply,tab) {
  // This worker takes the page's steps (seekBy, mediaSeekBy) to a player that adds them (its `steps`): the page sends
  // steps only where this says so. An earlier worker never says it, under any player.
  reply.carriesSteps=reply.steps===true;
  if(reply.mediaControls) {
    reply.tabMedia=!tab.mutedInfo?.muted;
    if(LuxAcris.browser==='firefox')
      reply.audible=tabAudibleFor(tab,reply.video);
  }
  return reply;
}

function closeNative() {
  if(pending.size) return;
  const connection=port;port=null;
  try { connection?.disconnect(); } catch {}
}

// A request of the extension's menu (popup.js), for this extension's own page alone (YouTube's page never sends one), or
// a processed page's Windows caption style (captionStyle). Nothing of it is kept; a connection opened for it alone
// closes after it.
async function fromMenu(request) {
  const {ownerTab=null}=await chrome.storage.session.get('ownerTab');
  const response=await native(request);
  if(ownerTab===null) closeNative();
  return response;
}
// The menu's Output device: the player's Output device page by name, and a pick of one there (the player's setting,
// one for both players).
const outputDevice=message=>fromMenu('value' in message ? {action:'device',value:message.value} : {action:'devices'});
// The menu's New versions, which the host answers itself (native_host.versions: the player need not run, nothing is
// asked online): read, or its switch set (one setting for both players).
const menuVersions=message=>fromMenu({action:'versions',...(typeof message.value==='boolean' ? {value:message.value} : {})});
// Windows' caption style for a site's subtitles drawn over the processed picture (processing/worker.js), which the host
// reads itself (native_host, caption_style); no answer where there is no browser connection or the player is older.
const captionStyle=()=>fromMenu({action:'captionStyle'});
// The page's line where this extension is older (shared.js, older), from its manifest as loaded,
// the one in its folder now and the player's version (a status's); none once closed for this loaded version in the
// browser session.
async function olderLine(player) {
  const loaded=chrome.runtime.getManifest().version;
  if((await chrome.storage.session.get('olderClosed')).olderClosed===loaded) return '';
  const folder=await fetch(chrome.runtime.getURL('manifest.json')).then(r=>r.json()).then(m=>m.version,()=>null);
  const older=LuxAcris.older(loaded,folder,player);
  return older ? LuxAcris.olderLine(older) : '';
}

async function handle(message, sender) {
  if(['outputDevice','versions'].includes(message.type) && !sender.tab && sender.url===chrome.runtime.getURL('popup.html'))
    return message.type==='versions' ? menuVersions(message) : outputDevice(message);
  if (!trustedTab(sender)) return {ok: false, error: "Only a YouTube tab can control the desktop player."};
  if(message.type==='audibility') return {audible:tabAudibleFor(sender.tab,message.video)};
  const tabId = sender.tab.id;
  const stored = await chrome.storage.session.get(['ownerTab','ownerVideo','preferredMode','playId','inPageOff']);
  const {ownerTab = null,ownerVideo = null} = stored;
  const preferredMode = stored.preferredMode || 'attached';
  // Why In the page cannot run in this browser, as the last switch-on found (connect); null where it can.
  const inPageOff = stored.inPageOff || null;
  if (message.type === "session")
    return {ok: true, active: ownerTab === tabId, mode: inPageOff ? 'detached' : preferredMode, inPageOff};
  if(['preference','mode'].includes(message.type) && message.value==='attached' && inPageOff)
    return {ok:false,error:inPageOff.tip};
  if(message.type==='preference' && ['attached','detached'].includes(message.value)) {
    await chrome.storage.session.set({preferredMode:message.value});
    return {ok:true};
  }
  if (message.type === "connect") {
    const video = LuxAcris.videoId(message.url);
    if (!video || video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    if ('fromVideo' in message && (ownerTab!==tabId || ownerVideo!==message.fromVideo || message.follow!==stored.playId))
      return {ok:false,released:true,error:'Playback moved to another tab.'};
    const running=await native({action:'status',page:null});
    if(running.ok && running.protocol!==7)
      return {ok:false,error:LuxAcris.browser === 'chromium' ? 'Restart the desktop player to finish this update, then enable the switch again.'
        : 'This Firefox add-on and player use different connection versions. Open Browser setup to find the matching add-on.'};
    // In the page where the player follows this browser's window and the page gives its place; else the Detached
    // window at once, saying why (shared.js, inPageOff).
    const off=LuxAcris.inPageOff(running,message.placeHidden===true);
    const wanted=await signInOn(sender.tab);
    // Only the sound settings carried by this handoff.
    const sound = {...(Number.isFinite(message.volume) ? {volume: Math.min(100, Math.max(0, message.volume))} : {}),
      ...(typeof message.muted === "boolean" ? {muted: message.muted} : {})};
    // The caption size chosen on YouTube (its step, or YouTube's Reset: a reading of its own, sent as its 100 %),
    // with when YouTube saved it: sent only where it differs from what the extension last read on this site in this
    // profile, a first reading too. A size is kept alone (YouTube saves one time for all its caption options, so a
    // time cannot tell the same size chosen again from another option changed), a Reset with its time (only Reset
    // writes an empty record: a newer one is a new Reset). It counts as read once the player has it: a handoff that
    // fails sends it again.
    const caption=message.caption, [captions,readKey]=captionRead(sender.tab,new URL(pageUrl(sender)).hostname);
    const read=!(Number.isInteger(caption?.written) && caption.written>0) ? null : Number.isInteger(caption.size)
      ? {size:caption.size} : caption.size==='reset' ? {size:'reset',written:caption.written} : null;
    const last=(await captions.get(readKey))[readKey];
    const changed=read && (read.size!==last?.size || read.written!==last?.written);
    // This open's hand-over: the id the player keeps for it, by which a late answer is known as this open's.
    const playId=crypto.randomUUID().replace(/-/g,'');
    let response = await requestSignin(sender.tab,{action: "open", playId, watchPlay:true, url: message.url, position: message.position, speed: message.speed, paused: message.paused,mode:off ? 'detached' : preferredMode,language:message.language || 'en',
      history:sender.tab.incognito===false ? (message.pageStart ? 'page' : 'auto') : 'off',
      // No page of the player's menu shown yet: the player gives this extension its pages one at a time.
      page:null,
      // The page says, with its statuses, whether YouTube plays a video after the one the player finished (upNext).
      upNext:true,
      // The audio track the page's player played, with the page's own video.
      ...(message.follow ? {follow:message.follow} : {}), ...(message.audio ? {audio:message.audio} : {}),
      // and the captions it showed, at the viewer's own switch
      ...(message.captions ? {captions:message.captions} : {}),
      ...(changed ? {captionSize:read.size==='reset' ? 0 : read.size,captionWritten:caption.written} : {}), ...sound},wanted);
    // An answer that came late (the player there: LuxAcris.sessionEnds) may hide an open the player took: its status
    // says, as the open's reply would have, with this open's hand-over (another browser's of the same video is not it).
    if(!response.ok && !LuxAcris.sessionEnds(response)) {
      const state=await native({action:'status',page:null});
      if(state.ok && !state.error && state.playId===playId) response=state;
    }
    // The player ended this tab's playback (its own window opened something): the tab's session ends, as at a status.
    if (response.released) await sessionEnded();
    if (response.ok) {
      // The player took the open, which replaced its file: nothing of this browser's is owed any more.
      await confirmed(SIGN_IN_KEYS);
      await (off ? chrome.storage.session.set({inPageOff:off}) : chrome.storage.session.remove('inPageOff'));
      await (read ? captions.set({[readKey]:read}) : captions.remove(readKey));
      // With the hand-over, its kind of window (signInKey), whose sign-in ends with it in a private window.
      await chrome.storage.session.set({ownerTab: tabId,ownerVideo:video,playId:response.playId || null,
        ownerKey:signInKey(sender.tab)});
      if (ownerTab !== null && ownerTab !== tabId) {
        chrome.tabs.sendMessage(ownerTab, {type: "released"}).catch(() => {});
      }
    }
    return response.ok ? {...await signinView(mediaView(response,sender.tab),wanted,sender.tab),inPageOff:off,
      older:await olderLine(running.version)} : response;
  }
  // Show log on the page's error note: the player's Playback log. The playback it was about has ended, so no tab
  // need own one; a connection made for it alone closes again.
  if (message.type === 'log') {
    const reply=await native({action:'log'});
    if(ownerTab===null) closeNative();
    return reply;
  }
  // Close on the page's notice: of a new version, the players' Close for it (the host keeps it, one for all players);
  // of this extension older than the player, kept for this loaded version in the browser session.
  if (message.type === 'dismiss') return native({action:'dismiss',value:message.value});
  if (message.type === 'olderClosed') {
    await chrome.storage.session.set({olderClosed:chrome.runtime.getManifest().version});
    return {ok:true};
  }
  if (ownerTab !== tabId) return {ok: false, released: true, error: "Another tab is playing in the desktop player. Turn on the switch to play this video there."};
  if(message.type==='transport') {
    const here=LuxAcris.videoId(pageUrl(sender));
    if(message.playId!==stored.playId || message.video!==ownerVideo ||
       (message.value!==null && here!==ownerVideo && (here || message.value.length))) return {ok:false};
    return native({action:'transport',playId:stored.playId,video:ownerVideo,value:message.value});
  }
  if(['mediaPause','mediaSeek','mediaSeekBy'].includes(message.type)) {
    const here=LuxAcris.videoId(pageUrl(sender));
    if(message.playId!==stored.playId || message.video!==ownerVideo || (here && here!==ownerVideo))
      return {ok:false};
    const action={mediaPause:'pause',mediaSeek:'seek',mediaSeekBy:'seekBy'}[message.type];
    return native({action,video:ownerVideo,value:message.value,...revisions(message)});
  }
  if(message.type==='followNote') {
    if(message.playId!==stored.playId || message.video!==ownerVideo) return {ok:false};
    return native({action:'followNote',video:ownerVideo,value:message.value});
  }
  if(message.type==='overlay') {
    let value={visible:false};
    try {
      const tab=await chrome.tabs.get(tabId);
      const window=await chrome.windows.get(tab.windowId);
      // Firefox draws its own address bar's suggestions inside its window, over the page: the picture hides while
      // the page has lost the focus within the focused window.
      const covered=LuxAcris.browser==='firefox' && window.focused && message.pageFocus===false;
      if(tab.active && window.state!=='minimized' && LuxAcris.videoId(tab.url)===ownerVideo && !covered) {
        if(!windowTokens.has(tab.windowId)) windowTokens.set(tab.windowId,crypto.randomUUID());
        // These fields come from the extension, never from the page.
        value={...message.value,windowToken:windowTokens.get(tab.windowId),focused:!!window.focused};
      }
    } catch {}
    return native({action:'overlay',video:ownerVideo,value});
  }
  if (message.type === "disconnect") {
    const state = await native({action: "release", video: ownerVideo || LuxAcris.videoId(pageUrl(sender)),
      ...(stored.playId ? {playId:stored.playId} : {})});
    await sessionEnded();
    return state;
  }
  if (message.type === "status") {
    const key=signInKey(sender.tab);
    const request={action: "status", ...(stored.playId ? {watchPlay:stored.playId} : {}), ...revisions(message),
      ...(key ? {signer:await signerOf(key)} : {}),
      // What YouTube does after the finished video, as the page sees it, for the playback this tab owns.
      ...(stored.playId && (message.upNext===null || typeof message.upNext==='boolean')
        ? {upNext:{playId:stored.playId,value:message.upNext}} : {})};
    const state = await native(request);
    if(state.ok && state.error && state.video===(ownerVideo || LuxAcris.videoId(pageUrl(sender))))
      await native({action:'release',video:state.video,...(stored.playId ? {playId:stored.playId} : {})});
    if (!state.ok || state.error) {
      if(LuxAcris.sessionEnds(state)) await sessionEnded();
      return state;
    }
    // Why In the page cannot run, as the host says it now: a player updated meanwhile gives way; the page's own reason
    // (Firefox hides its place) stays until a switch-on asks the page again.
    const off=inPageOff?.value===LuxAcris.IN_PAGE_HIDDEN.value ? inPageOff : LuxAcris.inPageOff(state,false);
    if(off?.value!==inPageOff?.value)
      await (off ? chrome.storage.session.set({inPageOff:off}) : chrome.storage.session.remove('inPageOff'));
    const wanted=key && !!(await chrome.storage.local.get(key))[key];
    // This browser's sign-in in use without its consent (an On whose answer was lost) is owed an Off, as at the
    // switch's Off: only a player that keeps whose sign-in it holds (signers) says that it is this browser's. What is
    // owed is asked.
    if(key && state.signers && state.signedIn && !(wanted && await cookiesAllowed())) await owe([key]);
    if((await chrome.storage.local.get('signinOwed')).signinOwed?.length) await settle();
    return {...await signinView(mediaView(state,sender.tab),wanted,sender.tab),inPageOff:off};
  }
  if (message.type === "signin") {
    if (message.video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    const key=signInKey(sender.tab);
    if (!key) return {ok:false, signedIn:false, error:privateSignInIssue.tip, signinIssue:privateSignInIssue};
    if(message.value===true) {
      // On is kept only once the player accepted it, for this tab's own hand-over. It owes its kind's Off from its
      // send: an On the player took but did not answer is ended, as an Off.
      await owe([key]);
      const response=await requestSignin(sender.tab,{action:'signin',video:message.video,
        ...(stored.playId ? {playId:stored.playId} : {}),...revisions(message)},true);
      // The player took it, which replaced its file: the choice saved with nothing of this browser's owed any more.
      if(response.ok) await confirmed(SIGN_IN_KEYS,{[key]:true});
      return signinView(response,true);
    }
    // Off: the choice and the Off owed in one write, then asked at once. It names this browser's sign-in (its signer),
    // whatever the player plays, and the tab's video for a player from before; unanswered, it is asked again (settle).
    await owe([key],{[key]:false});
    browserIssue=null;
    const response=await native({...await offRequest(key,message.video),...revisions(message)});
    await answered(key,response);
    await releaseCookies();
    return signinView(response,false);
  }
  if (LuxAcris.CONTROLS.includes(message.type)) {
    if (message.video !== LuxAcris.videoId(pageUrl(sender))) return {ok: false, error: "Video does not match this tab."};
    // byKey: a key left this volume, mute or speed: the player says it on the picture.
    const response=await native({action: message.type, video: message.video, value: message.value,
      ...(message.byKey===true ? {byKey: true} : {}), ...revisions(message)});
    if(response.ok && message.type==='mode') await chrome.storage.session.set({preferredMode:message.value});
    // A level drag shows a step on the player until its end or a pick (dragLeft)
    if(message.type==='preview' || message.type==='picture')
      dragTab=message.type==='preview' && Object.keys(message.value || {}).length ? tabId : null;
    return response;
  }
  // A page of another version than this worker's code (shared.js, WORKER_OLDER).
  return {ok: false, error: LuxAcris.WORKER_OLDER};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (typeof message?.type === 'string' && message.type.startsWith('processing-')) {
    if (LuxAcris.processing) processingMessage(message, sender).then(reply, () => reply({ok: false}));
    else reply({ok: false});
    return true;
  }
  // Serialize ownership changes, including simultaneous requests from two tabs.
  chain = chain.then(() => handle(message, sender)).catch(error => ({ok: false, error: error.message}));
  chain.then(reply);
  return true;
});
// The tab whose page's level drag shows a step on the player (the in-page menu, player-controls.js): when its
// page goes (the tab closed, another address or document in it) the drag ends there, which the page cannot do.
let dragTab=null;
function dragLeft(tabId) {
  if(dragTab!==tabId) return;
  dragTab=null;
  chain = chain.then(async () => {
    const {ownerTab,ownerVideo}=await chrome.storage.session.get(['ownerTab','ownerVideo']);
    if(ownerTab===tabId && ownerVideo) await native({action:'preview',video:ownerVideo,value:{}});
  }).catch(()=>{});
}
function tabLeft(tabId) {
  dragLeft(tabId);
  chain = chain.then(async () => {
    const {ownerTab,ownerVideo,playId}=await chrome.storage.session.get(['ownerTab','ownerVideo','playId']);
    if(ownerTab!==tabId) return;
    const state=await native({action:'status'});
    // Its own hand-over still plays (another browser's of the same video is not this tab's).
    if(state.ok && playId && state.playId===playId) {
      if(state.mode==='attached') await native({action:'release',video:ownerVideo,playId});
      else if(state.mediaControls) await native({action:'transport',video:ownerVideo,playId,value:[]});
    }
    await sessionEnded();
  }).catch(()=>{});
}
chrome.tabs.onRemoved.addListener(tabLeft);
chrome.tabs.onUpdated?.addListener((tabId,change,tab)=>{
  // Outside the allowed hosts the browser may omit the new URL entirely.
  if(change.url || change.status==='loading') {
    if(!trustedTab({tab,frameId:0})) {tabLeft(tabId);return;}
    dragLeft(tabId);
  }
  if(change.audible && LuxAcris.browser==='firefox' && trustedTab({tab,frameId:0})) {
    const video=LuxAcris.videoId(tab.url);
    if(video) chrome.tabs.sendMessage(tabId,{type:'audible',video},{frameId:0}).catch(()=>{});
  }
});

// The extension installed or updated: a cookies permission no sign-in uses is given back (a build that
// asked for it at install leaves it granted). A browser update keeps it: the user may just have allowed it.
chrome.runtime.onInstalled?.addListener(details => {
  if (LuxAcris.processing) syncSites();
  // An update also ends the private window's hand-over this worker knew of (its session's record is gone): its
  // sign-in ends, while it is on.
  if(['install','update'].includes(details?.reason)) chain = chain.then(async()=>{
    await releaseCookies();
    if((await chrome.storage.local.get('signInIncognito')).signInIncognito) {await owe(['signInIncognito']);await settle();}
  }).catch(() => {});
});
chrome.permissions?.onRemoved?.addListener(change => {
  if (LuxAcris.processing) syncSites();
  // The cookies permission taken back (in the popup or the browser's settings) while the sign-in is on: it is off in
  // both kinds of window, and the player stops using this browser's, whatever it plays and with no tab (settle); a
  // player from before, the one a tab plays (ownerVideo, there while one does). (Given back by the last Off in the
  // page, both were off already and the player was asked.)
  if(change?.permissions?.includes('cookies') || change?.data_collection?.some(k => COOKIES.data_collection?.includes(k))) chain = chain.then(async () => {
    const stored=await chrome.storage.local.get(SIGN_IN_KEYS);
    if(SIGN_IN_KEYS.some(k=>stored[k])) {
      const {ownerVideo=null}=await chrome.storage.session.get('ownerVideo');
      await owe(SIGN_IN_KEYS,{signIn:false,signInIncognito:false});
      await settle(ownerVideo);
    }
    // Firefox can revoke one part by itself. Finish returning the grant after turning sign-in off.
    if (COOKIES.data_collection) await releaseCookies();
  }).catch(() => {});
});
// An Off owed is asked again as the worker starts (an alarm need not outlive the browser) and at its alarm.
chain = chain.then(settle).catch(() => {});
chrome.alarms.onAlarm.addListener(alarm => {if(alarm.name===ASK_AGAIN) chain = chain.then(settle).catch(() => {});});
