// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
(() => {
  // Listen from the beginning of the visit, before YouTube applies its own starting time.
  if (LuxAcris.returnStamp) return;
  const mainVideo=()=>document.querySelector('#movie_player video.html5-main-video');
  const otherTimeline=()=>!!document.querySelector('#movie_player.ad-showing, #movie_player.ad-interrupting');
  const stampKey=href=>JSON.stringify([LuxAcris.videoId(href), LuxAcris.timestamp(href,null)]);
  function playlistEntry() {
    const params=new URL(location.href).searchParams;
    return JSON.stringify([params.get('list'),params.get('index')]);
  }
  let clicked=null, recovery=null;
  try {
    clicked=JSON.parse(sessionStorage.getItem('luxacris-followed-stamp'));
    sessionStorage.removeItem('luxacris-followed-stamp');
    recovery=sessionStorage.getItem('luxacris-return-stamp');
    sessionStorage.removeItem('luxacris-return-stamp');
  } catch {}
  const key=stampKey(location.href), referrer=document.referrer;
  const fromYoutube=referrer && /(^|\.)youtube\.com$|^youtu\.be$/.test(new URL(referrer).hostname);
  const fresh=performance.getEntriesByType?.('navigation')[0]?.type==='navigate';
  const arrival=fresh && LuxAcris.timestamp(location.href,null)!==null && recovery!==key &&
    (clicked?.key===key ? clicked.picked : !history.state?.luxacrisTimestampUsed &&
      (!fromYoutube || LuxAcris.videoId(referrer)===LuxAcris.videoId(location.href)));
  // A reused video element may still be showing the previous visit's frame.
  const newVisit=(key,arrival=false,cold=false)=>({key,entry:playlistEntry(),arrival,cold,picked:false,reported:null});
  let visit=newVisit(key,arrival,true), departure=null, gesture=null;
  clicked=null;
  function currentVisit() {
    const next=stampKey(location.href);
    if(visit.key!==next || visit.entry!==playlistEntry()) {
      visit=newVisit(next,clicked?.key===next && clicked.picked);
      clicked=null;gesture=null;
    }
    return visit;
  }
  // A tab's sound notification can precede DOMContentLoaded or arrive after Pause.
  // Match it to the main element, source and visit that were playing in this document.
  let lastPlaying=null;
  const mediaSound={
    heard:false,
    sample() {
      const video=mainVideo();
      if(!video || video.paused || video.muted || video.volume<=0) return null;
      return {visit:currentVisit(),video,src:video.currentSrc};
    },
    remember(videoId,sample) {
      if(sample && sample.visit===currentVisit() && sample.video===mainVideo() &&
          sample.src===sample.video.currentSrc && videoId && videoId===LuxAcris.videoId(location.href)) {
        mediaSound.heard=true;lastPlaying=null;
      }
    }
  };
  if(LuxAcris.browser==='firefox') {
    chrome.runtime.onMessage.addListener(message=>{
      if(message.type==='audible') mediaSound.remember(message.video,mediaSound.sample() || (lastPlaying?.video.paused && lastPlaying));
    });
  }
  function playing(event) {
    if(mediaSound.heard || event && event.target!==mainVideo()) return;
    const sample=mediaSound.sample(), video=LuxAcris.videoId(location.href);
    if(!sample || !video) return;
    if(LuxAcris.browser==='firefox') {
      lastPlaying=sample;
      // The tab may already have become audible before this player started.
      chrome.runtime.sendMessage({type:'audibility',video}).then(reply=>{
        if(reply?.audible) mediaSound.remember(video,sample);
      }).catch(()=>{});
    } else if(event || sample.video.played.length) {
      // Chromium grants its controller when the unmuted page player starts.
      mediaSound.remember(video,sample);
    }
  }
  document.addEventListener('playing',playing,true);
  playing();
  document.addEventListener('yt-navigate-start',()=>{gesture=null;lastPlaying=null;departure=visit;},true);
  document.addEventListener('yt-navigate-finish',()=>{
    // A playlist can commit another occurrence at exactly the same address.
    if(currentVisit()===departure) visit=newVisit(visit.key);
    departure=null;
  });
  window.addEventListener('pagehide',()=>{
    if(clicked) try {sessionStorage.setItem('luxacris-followed-stamp',JSON.stringify(clicked));} catch {}
    visit=newVisit(stampKey(location.href));
    departure=gesture=clicked=lastPlaying=null;mediaSound.heard=false;
  });
  function seekInput(event) {
    if(!LuxAcris.trusted(event)) return;
    gesture=null;
    const origin=event.composedPath()[0];
    const video=mainVideo();
    if(!video || !origin?.closest || otherTimeline())
      return;
    const bar=origin.closest('#movie_player .ytp-progress-bar, #movie_player .ytp-progress-bar-container');
    const play=origin.closest('#movie_player .ytp-play-button') || origin===video;
    if(event.type==='keydown') {
      if(event.ctrlKey || event.metaKey || event.altKey || origin.isContentEditable ||
          origin.closest('input,textarea,select,[role=textbox],[contenteditable=true]')) return;
      if(!/^(?:[0-9jl]|Home|End|ArrowLeft|ArrowRight)$/i.test(event.key) &&
          !(video.ended && /^(?:k| |Enter)$/i.test(event.key))) return;
      if(!bar && origin.closest('[role=slider],button,a[href]') && !play) return;
    } else if(event.button!==0 || (!bar && !(play && video.ended))) return;
    const current=currentVisit();
    gesture={href:location.href,video,input:event.type};
    if(video.ended && play) current.picked=true;
  }
  window.addEventListener('pointerdown',seekInput,true);
  window.addEventListener('keydown',seekInput,true);
  window.addEventListener('pointercancel',()=>{gesture=null;},true);
  function endInput() {
    const ending=gesture;
    if(ending) setTimeout(()=>{if(gesture===ending && !ending.video?.seeking) gesture=null;},0);
  }
  window.addEventListener('pointerup',endInput,true);
  window.addEventListener('keyup',endInput,true);
  document.addEventListener('click',event=>{
    if(!LuxAcris.trusted(event) || event.button!==0 || event.ctrlKey || event.metaKey || event.shiftKey ||
        event.altKey || otherTimeline()) return;
    const link=event.target.closest?.('a[href]');
    clicked=null;
    if(!link || (link.target && link.target!=='_self') || link.hasAttribute('download') ||
        !LuxAcris.videoId(link.href) || LuxAcris.timestamp(link.href,null)===null) return;
    // A listing can carry YouTube's own progress in its thumbnail or title.
    const listing='#thumbnail, ytd-thumbnail, #video-title, #video-title-link, ytd-playlist-panel-video-renderer, ' +
      '[class*="lockup-metadata-view-model"][class*="__title"]';
    clicked={key:stampKey(link.href),picked:!event.target.closest(listing) && !link.querySelector('img')};
    if(clicked.picked && LuxAcris.videoId(link.href)===LuxAcris.videoId(location.href)) {
      gesture={href:location.href,video:mainVideo()};
      endInput();
    }
  },true);
  function timeChanged(event) {
    if(event.target!==mainVideo()) return;
    const current=currentVisit();
    if(otherTimeline()) {current.reported=null;gesture=null;return;}
    current.reported=event.target;
    if(event.type==='seeking' && gesture?.href===location.href && gesture.video===event.target) {
      current.picked=true;
      clicked=null;
    }
    if(event.type==='seeking' || gesture?.input!=='pointerdown') gesture=null;
  }
  document.addEventListener('timeupdate',timeChanged,true);
  document.addEventListener('seeking',timeChanged,true);
  function pageTime(current,video,manual) {
    if(!video || video.readyState<1 || (video.error && !video.currentTime)) return null;
    if(current.reported!==video && (!manual || !current.cold)) return null;
    if(current.arrival && !current.picked && !video.currentTime) return null;
    return video.currentTime;
  }
  LuxAcris.returnStamp=href=>{
    try {sessionStorage.setItem('luxacris-return-stamp',stampKey(href));} catch {}
  };
  const install=()=>installYoutubePlayer(mainVideo,otherTimeline,currentVisit,pageTime,mediaSound);
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',install,{once:true});
  else install();
})();

function installYoutubePlayer(mainVideo,otherTimeline,currentVisit,pageTime,mediaSound) {
  document.documentElement.dataset.luxacrisInstalled = 'true';
  let active=false, busy=false, switching=false, lastVideo=null, playbackVisit=null, lastNotice, lastUnplaced, settingsShown, state=null, lastPoll=0;
  // The notices of New versions in the note's notice form (notice): this extension older than the player, as the
  // worker found at the switch-on (`older`), and the release its Close named until the status no longer has it.
  let olderNotice='', closedRelease=null;
  let restored=false, suppress=false, navigating=false, lastSeen=LuxAcris.videoId(location.href);
  let pendingReturn=null;
  // The page's own player may not come back after a long hold: its video never loads, or it stalls
  // at the restored time. Past these limits the way out is the page's own reload, at that time.
  const RESTORE_LIMIT=10000, STALL_LIMIT=10000;
  let restoreSince=0, watching=null;
  // A page reloaded for a paused video (reloadAt): the video's first play there, unless the user's,
  // is paused again.
  let pauseOnce=null;
  try {pauseOnce=sessionStorage.getItem('luxacris-paused');sessionStorage.removeItem('luxacris-paused');} catch {}
  let revision=0, controlRevision=0, suspended=false, signinRequest=null;
  const lastEdit=new Map();   // the latest optimistic change to each setting, for a refused command
  // The default playback location, and why In the page cannot run in this browser (null where it can: shared.js,
  // inPageOff), as the worker last said.
  let preferredMode='attached', inPageOff=null, overlayBusy=false, lastOverlay=0;
  let overlayQueued=false, overlayForce=false, overlayScheduled=false, lastFrame='';
  const OVERLAY_HEARTBEAT=1000;
  const overlay=LuxAcrisOverlay();
  const held=new Map();
  // One desktop completion, until Replay, release or the following handoff. Its tail owns
  // only the temporary mute and visibility of the media element it actually started.
  let pageEnd=null, destination=null;
  const siteAd=()=>!!pageEnd && otherTimeline();
  const nextPage=()=>pageEnd && currentVisit()!==playbackVisit;
  const loaded=response=>response?.loaded && !response.loading;
  function pageView() {
    const video=LuxAcris.videoId(location.href);
    const here=video && state?.video===video && !navigating && !switching && !suspended ? state : null;
    const current=active && playbackVisit===currentVisit() ? here : null;
    let phase='off';
    if(video && !suspended && (active || switching))
      phase=current ? (loaded(current) ? 'loaded' : 'opening') : 'switching';
    return {phase,siteAd:siteAd(),state:current,seekable:phase==='loaded' && current.duration>0,error:here?.error,
      active,switching,signinPending:signinRequest===revision,mode:state?.mode || preferredMode,inPageOff};
  }
  // The actual controls for this visit decide where a track key can go.
  function trackButton(track) {
    const selector=track==='previous' ? '.ytp-prev-button' : '.ytp-next-button';
    return [...document.querySelectorAll('#movie_player '+selector)].find(button=>
      !button.disabled && button.getAttribute('aria-disabled')!=='true' &&
      (LuxAcris.videoId(button.href) ||
       button.getClientRects().length && getComputedStyle(button).visibility!=='hidden'));
  }
  function desktopTransport() {
    return pageView().phase==='loaded' && !siteAd() && !nextPage();
  }
  const mediaSession=navigator.mediaSession;
  function ownsPlayback() {
    return active && !suspended && loaded(state) && !siteAd() &&
      (desktopTransport() || !LuxAcris.videoId(location.href) || navigating && !!pageSession);
  }
  // The media buttons the page last asked of the player for its playback ([playId, buttons]), and as the player's
  // status last said it holds them.
  let representative=null, pageSession='', lastTransport='', heldTransport='';
  // A media key's seek (the browser's or the system's) where the page shows the player is the page's own, through its
  // one seek queue: a time (seekto) or a step the player adds to where the viewer is going (seekbackward,
  // seekforward). Elsewhere (another page of the site, a navigation) it goes as the media request, for the playback
  // the page holds.
  function mediaSeek(value,step=false) {
    if(!ownsPlayback() || !Number.isFinite(value)) return;
    if(pageView().state) step ? ui.seekBy(value) : ui.seekTo(value);
    else if(step) control('mediaSeekBy',value);
    else control('mediaSeek',Math.max(0,Math.min(state.duration || 604800,604800,value)));
  }
  const mediaActions={
    play:()=>{if(ownsPlayback()) control('mediaPause',false);},
    pause:()=>{if(ownsPlayback()) control('mediaPause',true);},
    stop:()=>{if(ownsPlayback()) control('mediaPause',true);},
    seekto:({seekTime})=>mediaSeek(seekTime),
    seekbackward:({seekOffset})=>mediaSeek(-(seekOffset ?? 5),true),
    seekforward:({seekOffset})=>mediaSeek(seekOffset ?? 5,true)
  };
  // Chromium ignores Pause on a suspended audio-focus session even when the page
  // declares itself playing. Represent the desktop stream in the tab's one session.
  // Eight seconds of 8 kHz 16-bit mono digital silence qualifies as media playback.
  function browserTransport(wanted,paused) {
    if(!wanted || representative?.refused) {
      if(representative?.url) {
        const {audio,url}=representative;
        audio.removeAttribute('src');audio.load();audio.remove();URL.revokeObjectURL(url);
        representative={refused:true};
      }
      if(!wanted) representative=null;
      return false;
    }
    if(!representative) {
      const header=Uint8Array.from(atob('UklGRiT0AQBXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQD0AQA='),c=>c.charCodeAt(0));
      const url=URL.createObjectURL(new Blob([header,new Uint8Array(128000)],{type:'audio/wav'}));
      const audio=new Audio(url);
      audio.loop=true;audio.hidden=true;audio.id='luxacris-media-audio';
      document.documentElement.append(audio);
      representative={audio,url,starting:false,started:false,refused:false};
    }
    const r=representative;
    if(!r.starting && (!r.started || !paused && r.audio.paused)) {
      r.starting=true;
      r.audio.play().then(()=>{r.started=true;},()=>{r.refused=true;}).finally(()=>{
        if(representative===r) {r.starting=false;syncTransport();}
      });
    } else if(r.started && paused && !r.starting && !r.audio.paused) r.audio.pause();
    return r.started;
  }
  document.addEventListener('luxacris-media-connected',event=>{
    // Chrome invalidates extension APIs on reload. Firefox removes this listener.
    if(active && chrome.runtime.id) event.preventDefault();
  });
  function syncTransport() {
    const current=ownsPlayback() && state?.mediaControls && state.playId;
    // Return only to a site player that has established a controller in this document.
    if(current && representative?.refused && mediaSound.heard) {
      if(!switching) disconnect('The browser blocked media controls. Playback returned to YouTube.');
      return;
    }
    const tracks=current && desktopTransport() && !navigating ? ['previous','next'].filter(trackButton) : [];
    const paused=state?.paused || !!state?.end;
    const eligible=state && ('audible' in state ? mediaSound.heard : state.tabMedia);
    const browser=browserTransport(current && mediaSession && eligible,paused);
    const description=browser ? JSON.stringify({
      tracks, playback:paused ? 'paused' : 'playing', title:state.mediaTitle || 'Video',
      duration:state.duration, speed:state.speed || 1, position:state.position || 0
    }) : current && mediaSession ? JSON.stringify({window:true,tracks:[]}) : '';
    if(description!==pageSession) {
      // The page world swaps the complete site session. Only isolated handlers issue commands.
      document.dispatchEvent(new CustomEvent('luxacris-media-owner',{detail:description}));
      if(browser) {
        for(const [name,handler] of Object.entries(mediaActions)) mediaSession.setActionHandler(name,handler);
        for(const track of tracks) mediaSession.setActionHandler(track+'track',()=>{
          if(desktopTransport()) trackButton(track)?.click();
        });
      }
      pageSession=description;
    }
    if(!active || !state?.mediaControls || !state.playId) {lastTransport='';return;}
    if(representative?.starting && !representative.started) return;
    const windowOwns=current && !browser;
    const value=windowOwns ? tracks : null;
    const key=JSON.stringify([state.playId,value]);
    if(key===lastTransport) return;
    lastTransport=key;
    send({type:'transport',playId:state.playId,video:state.video,value}).then(reply=>{
      if(!reply?.ok && lastTransport===key && active && reply?.error) ui.render(reply.error);
    });
  }
  // The notice due now, where nothing plays in the page, as the local player says its notice only on its home page:
  // while the desktop player holds the page (not YouTube's own ad or its next video) and its video opens, is paused or
  // has ended. This extension older first, then a new version (the status's `release`, the players' rule:
  // native_host.status_extras). Its words carry no version number; the release page stays in this script, out of
  // YouTube's document. A Close of the release hides it once the player's record kept it.
  function notice() {
    const {phase,state:current,siteAd}=pageView();
    if(!['opening','loaded'].includes(phase) || siteAd || phase==='loaded' && !current.paused && !current.end)
      return null;
    if(olderNotice)
      return {key:olderNotice,text:olderNotice,close:()=>{olderNotice='';send({type:'olderClosed'});render();}};
    const release=current.release;
    if(!release || release.tag===closedRelease) return null;
    return {key:release.tag,text:release.text,
      download:{tip:release.tip,open:()=>window.open(release.page,'_blank','noopener,noreferrer')},
      close:async()=>{if((await send({type:'dismiss',value:release.tag}))?.ok) {closedRelease=release.tag;render();}}};
  }
  const ui=LuxAcrisControls({getState:pageView,connect,disconnect,control,notify:render,showLog,notice});
  // The note's owner: who wrote it last (a return writes its later lines, say, only while the note is still its
  // own: any other note, its Close, the page navigating or leaving ends that), and whether it is the desktop
  // player's own report that it cannot play the video (`failed`, a reply's `cannotPlay`): an error, kept until it is
  // closed, another note takes its place or YouTube opens another video. A reply to a request asked in an earlier
  // visit (`asked`) has no note to write.
  let noteOwner=null, noteFailed=false;
  function render(message,owner=null,failed=false,asked=currentVisit()) {
    if(asked!==currentVisit()) message=undefined;
    if(message!==undefined) {noteOwner=owner;noteFailed=!!message && failed;}
    ui.render(message,failed);
    syncTransport();
  }
  function confirmLoad(response) {
    if(noteOwner==='opening' && response?.ok && loaded(response) && response.video===LuxAcris.videoId(location.href))
      render('');
  }
  const mount=()=>ui.mount();
  const mutations={subtree:true,childList:true,attributes:true,attributeFilter:['class'],attributeOldValue:true};
  const timelineClasses=classes=>(classes || '').split(/\s+/).filter(c=>
    ['ad-showing','ad-interrupting','ended-mode','countdown-running'].includes(c)).sort().join(' ');
  const observer=new MutationObserver(records=>{
    if(!records.some(r=>r.type==='childList' || r.target.id==='movie_player' &&
        timelineClasses(r.oldValue)!==timelineClasses(r.target.className))) return;
    mount();scheduleOverlay();
    if(pageEnd) followPage();
    syncTransport();
  });
  observer.observe(document.documentElement,mutations);
  async function disconnect(reason='') {
    if(switching) return;
    const operation=++revision;
    switching=true;
    busy=true;
    render();
    const response=await send({type:'disconnect'});
    if(operation!==revision || suspended) return;
    active=false;busy=false;switching=false;
    ui.close();
    // A release the desktop player refused (it has another video now) says why; the page returns at the
    // last time it knew.
    release(true,response?.ok?response:state,response?.ok?reason:response?.error);
  }
  // Show log on the note's error: the desktop player's Playback log; where it cannot, the note says why.
  async function showLog() {
    const asked=currentVisit(), reply=await send({type:'log'});
    if(!reply?.ok) render(reply?.error || 'Player disconnected.',null,false,asked);
  }
  async function send(message) {
    let reply;
    try { reply=await chrome.runtime.sendMessage(message); }
    catch { return {ok: false, error: "Extension reloaded. Refresh this YouTube tab."}; }
    // A worker of an earlier version (shared.js, WORKER_OLDER) refused a request it does not know in its own words.
    return reply?.error===LuxAcris.UNKNOWN_BEFORE ? {...reply,error:LuxAcris.WORKER_OLDER} : reply;
  }
  const META=['storyboard','chapters','subtitleMenu'];
  function withMeta(response, known) {
    if(response?.ok && known!==undefined && response.metaRevision===known)
      for(const key of META) if(!(key in response) && key in state) response[key]=state[key];
    return response;
  }
  // The menu pages and keys of an older host, and this host's rows and keys, come only when they fit (an
  // older host's: when they changed, menuRevision); otherwise the page keeps the ones it has. Not the
  // pages' revisions: without them no page held here counts as the player's.
  const MENU=['menu','keys','menuRevision','menuRows'];
  function withMenu(response) {
    if(response?.ok && state && !('menu' in response) && !('keys' in response))
      for(const key of MENU) if(key in state) response[key]=state[key];
    return response;
  }
  // What the page already holds, sent with each request so the reply leaves it out, and the player's page
  // its menu shows (or shows after the request: `shows`), which the reply brings where it changed.
  function revisionsHeld(shows) {
    const revisions=ui.shown(shows);
    if(Number.isInteger(state?.metaRevision)) revisions.metaRevision=state.metaRevision;
    if(Number.isInteger(state?.menuRevision) && 'menu' in state) revisions.menuRevision=state.menuRevision;
    return revisions;
  }
  function videos() { return [...document.querySelectorAll("#movie_player video.html5-main-video")]; }
  function hold(event) {
    if(!suppress) return;
    if(!LuxAcris.videoId(location.href)) {
      for(const [video,previous] of held)
        if(video.isConnected && video.currentSrc===previous.heldSource && !video.paused) video.pause();
      return;
    }
    if(pageEnd) followPage(event);
    if((pageEnd && navigating) || siteAd() || nextPage()) return;
    for(const video of held.keys()) if(!video.isConnected) held.delete(video);
    for(const video of videos()) {
      if(!held.has(video)) held.set(video,{paused:video.paused});
      held.get(video).heldSource=video.currentSrc;
      if(!video.paused && video!==pageEnd?.tail?.video) {
        if(otherTimeline() || currentVisit()===destination?.visit) held.get(video).source=video.currentSrc;
        video.pause();
      }
    }
  }
  function parkTail() {
    const tail=pageEnd?.tail;
    if(!tail) return;
    pageEnd.tail=null;
    const {video,muted,visibility}=tail;
    // Once YouTube has replaced the content with an ad its playback belongs to the site.
    if(!otherTimeline() && video.currentSrc===tail.src && !video.paused) video.pause();
    if(video.muted && tail.muteLabel===ui.muteLabel()) video.muted=muted;
    video.style.visibility=visibility;
  }
  function pageWaits() {
    return [...document.querySelectorAll('dialog[open],[aria-modal=true]')].some(dialog=>dialog.getClientRects().length);
  }
  function pageError() {
    return !!document.querySelector('#movie_player .ytp-error-content-wrap, ytd-player-error-message-renderer')?.getClientRects().length;
  }
  function followNote(reason) {
    if(noteOwner===reason) return;
    render(LuxAcris.FOLLOW_NOTES[reason],reason);
    if(state?.mode==='detached' && state.playId)
      send({type:'followNote',value:reason,video:state.video,playId:state.playId});
  }
  // What the page sees YouTube do after the video the desktop player finished: true once it committed to another video
  // (its countdown runs, or it moved to another video's page, which the page hands over), false once it settled on
  // nothing (a page waiting for the viewer, a move to a page with no video), 'end' for its end screen with no countdown,
  // null for nothing yet (an ad).
  function endSeen() {
    return otherTimeline() ? null
      : pageWaits() || ['blocked','unavailable'].includes(noteOwner) ? false
      : nextPage() ? !!LuxAcris.videoId(location.href)
      : document.querySelector('#movie_player.countdown-running') ? true
      : pageEnd.phase==='delivered' || document.querySelector('#movie_player.ended-mode') ? 'end' : null;
  }
  // The end's answer to what the page sees (endSeen): its end screen with no countdown is a stop once the countdown it
  // showed went (the viewer cancelled it: at its end YouTube moves to the next video first), else once still there at
  // a second look (`settled`: the status before saw it too; a playlist moves on a moment after showing it).
  function endAnswer(end,seen,settled) {
    return seen!=='end' ? seen : end.said===true || settled ? false : null;
  }
  // The end's answer, sent with each status while the page plays that end (the player's Up next, which keeps Windows HDR
  // on for the video YouTube plays next): a stop stays the end's answer until YouTube commits to another video; null
  // until YouTube decides. No status goes while YouTube moves (tick).
  function nextHeld() {
    const end=pageEnd;
    if(!end || !state?.playId) return {};
    const seen=endSeen(), now=endAnswer(end,seen,end.seen==='end');
    end.seen=seen;
    if(now!==null) end.said=now;
    end.sent=now===null && end.said===false ? false : now;
    return {upNext:end.sent};
  }
  // The end the desktop player reached: YouTube sees its end (followEnd); a commit or a stop goes to the player at once
  // (a status), not with the next timed one: a page out of view runs its timers about once a minute after a while.
  function followPage(event) {
    followEnd(event);
    const end=pageEnd, now=end && endAnswer(end,endSeen(),false);
    if(end && active && !busy && !navigating && state?.playId && (now===true || now===false) && now!==end.sent) poll();
  }
  function followEnd(event) {
    const end=pageEnd;
    if(!end || !active || switching) return;
    const video=videos()[0], tail=end.tail;
    if(tail && (navigating || video!==tail.video || video?.currentSrc!==tail.src || otherTimeline() ||
        !video.muted || video.currentTime<tail.start ||
        event?.type==='pause' && event.target===video && video.paused && !video.ended &&
        !document.querySelector('#movie_player.ended-mode'))) {
      parkTail();
      if(video===tail.video && !navigating && !otherTimeline() && video.currentSrc===tail.src) {
        end.phase='blocked';followNote('blocked');
      }
    }
    const ad=otherTimeline();
    if(ad) followNote('ad');
    else {
      if(navigating || end.phase==='replay') return;
      if(pageWaits()) {parkTail();followNote('prompt');return;}
      if(video?.error || pageError()) {
        parkTail();followNote('unavailable');return;
      }
    }
    if(ad || nextPage()) {
      ui.putBackSound();      // YouTube's own player plays: its own sound, until the follow
      // Resume only the media that the hold paused. Wait for the successor's own content clock.
      const source=held.get(video)?.source;
      held.delete(video);
      if(video?.paused && source===video.currentSrc) video.play().catch(()=>{});
      if(!ad && video && !video.paused && event?.target===video && ['play','playing','timeupdate'].includes(event.type) &&
          pageTime(currentVisit(),video,false)!==null) connect(false);
      return;
    }
    if(end.tail) {
      // YouTube can show its countdown before the media element has rendered its last sample.
      // Let the element finish. Pausing at the first sight of that countdown also pauses YouTube.
      const ended=event?.type==='ended' && event.target===end.tail.video;
      if(ended || document.querySelector('#movie_player.ended-mode')) end.phase='delivered';
      if(ended || end.phase==='delivered' && end.tail.video.paused) parkTail();
    }
    if(end.phase==='delivered' && noteOwner==='ad') render('');
    if(end.phase==='blocked' && (event?.type==='visibilitychange' && !document.hidden ||
        event?.target===video && event?.type==='loadedmetadata')) end.phase='pending';
    if(end.phase!=='pending' || end.tail) return;
    if(!video || !Number.isFinite(video.duration) || video.duration<=0) {
      followNote('unavailable');return;
    }
    if(['ad','blocked','prompt','unavailable'].includes(noteOwner)) render('');
    // YouTube set the element to loop: the browser would repeat without an end screen.
    if(video.loop) {control('pause',false);return;}
    const attempt=end.tail={video,src:video.currentSrc,muted:video.muted,muteLabel:ui.muteLabel(),visibility:video.style.visibility};
    video.muted=true;
    video.style.visibility='hidden';
    video.currentTime=Math.max(0,video.duration-.001);
    attempt.start=video.currentTime;
    video.play().catch(()=>{
      if(pageEnd!==end || end.tail!==attempt) return;
      parkTail();end.phase='blocked';
      followNote('blocked');
    });
  }
  function replayPage(position) {
    if(!pageEnd || nextPage() || otherTimeline()) return;
    parkTail();pageEnd.phase='replay';
    const video=videos()[0];
    if(video && Number.isFinite(video.duration)) {video.pause();video.currentTime=position;}
  }
  function syncPageEnd() {
    const visit=currentVisit();
    if(pageEnd && !state.seeking && state.end!=='finished') {
      if(nextPage()) destination={visit,adMute:pageEnd.adMute};
      else if(pageEnd.phase!=='replay') replayPage(state.position);
      parkTail();pageEnd=null;
      if(noteOwner==='ad') render('');
      hold();
    }
    // A restart can leave YouTube parked on the successor of this desktop visit.
    if(!active || switching || navigating || state.seeking || !loaded(state) || state.video!==lastVideo) return;
    if(visit!==playbackVisit && visit!==destination?.visit) return;
    if(state.end==='finished') {
      if(!pageEnd) pageEnd={phase:'pending',tail:null,adMute:destination?.adMute};
      followPage();
    } else if(visit===playbackVisit) {
      if(state.endNote && noteOwner!=='stopped') render(state.endNote,'stopped');
      else if(!state.endNote && ['ad','unavailable','blocked','prompt','stopped'].includes(noteOwner)) render('');
    }
  }
  // A session's end: the page's videos go on as they were, and the one the desktop player played returns at
  // its time (restorePlayback, while it waits for the video). The return owns the note (say); with nothing to
  // return, the note says why the session ended, or that the switch is off. `failed`: the reason is the desktop
  // player's own report that it cannot play the video; `asked`: the visit the reply was asked in (render).
  function release(resume = false, playback = null, reason = '', failed = false, asked = currentVisit()) {
    const siteOwnsEnd=pageEnd && (pageEnd.phase==='delivered' || nextPage() || siteAd());
    const returningHere=playbackVisit===currentVisit() && playback?.video===LuxAcris.videoId(location.href);
    if(siteOwnsEnd && !resume) {
      const video=mainVideo(), visit=currentVisit();
      // YouTube can replace a loading ad's source and retry it. A play on the original
      // source belongs to the page, including a Media Session Play before its first frame.
      if(video && otherTimeline() && video.readyState<2) {
        const src=video.currentSrc, operation=revision;
        video.addEventListener('play',()=>{
          if(operation===revision && visit===currentVisit() && otherTimeline() && video===mainVideo() &&
              video.currentSrc!==src) video.pause();
        },{once:true});
      }
      video?.pause();
    }
    parkTail();pageEnd=null;
    ui.putBackSound();      // YouTube's own player takes over: its own sound
    destination=null;
    suppress = false;
    for (const [video, previous] of held) {
      if (!siteOwnsEnd && (resume === "previous" || (resume === true && !returningHere))
          && !previous.paused && video.isConnected) {
        video.play().catch(() => {});
      }
    }
    held.clear();
    if(!siteOwnsEnd && resume === true && returningHere) {
      const ending=noteOwner=pendingReturn={...playback,reason,failed};restoreSince=Date.now();
      say(ending,'Restoring browser playback…');
      const video=document.querySelector('#movie_player video.html5-main-video');
      if(otherTimeline()) {
        // The page's own player resumes as it is; the saved position waits for the video. A refusal is
        // the waiting restore's: said while it still waits.
        video?.play().catch(()=>pendingReturn===ending &&
          say(ending,'','Press play in the page to return to your saved position.'));
      }
      restorePlayback();
    } else if(resume === true || reason) render(reason || 'Disconnected from the desktop player.',null,failed,asked);
  }
  // A return's line while it owns the note: why its session ended, else how the return goes; then what the
  // viewer is to do, if anything.
  function say(ending,text,action='') {
    if(noteOwner===ending) render([ending.reason || text,action].filter(Boolean).join(' '),ending,ending.failed);
  }
  // The audio track YouTube's player plays, {video, key, name, captions}, null where it cannot be read, with the
  // captions it shows ('off', {language, generated}, or null): page-audio.js answers at once, in YouTube's world, also
  // after setting the track `key` asked for.
  function pageAudio(key) {
    let reading=null;
    const take=event=>{
      try {
        const got=JSON.parse(event.detail);
        const captions=got?.captions;
        reading=got && {video:LuxAcris.videoId(String(got.url)),key:String(got.key || ''),name:String(got.name || ''),
          captions:captions==='off' ? 'off' : typeof captions?.language==='string' && typeof captions.generated==='boolean'
            ? {language:captions.language,generated:captions.generated} : null};
      } catch {}
    };
    document.addEventListener('luxacris-audio',take);
    document.dispatchEvent(key===undefined ? new Event('luxacris-audio-read') : new CustomEvent('luxacris-audio-set',{detail:key}));
    document.removeEventListener('luxacris-audio',take);
    return reading;
  }
  // The caption size set in YouTube's caption options, as YouTube keeps those options once one is chosen (its
  // stored entry: the options chosen as JSON text, when it last saved them, until when they hold): {size, written},
  // the size its step or 'reset' (an empty object, which YouTube's Reset writes); null where YouTube keeps no size,
  // an expired entry, or it cannot be read. Read at each handoff: the worker sends it on where it changed since it
  // last read it on this site in this browser profile (background.js, captionRead).
  function captionChoice() {
    try {
      const kept=JSON.parse(localStorage.getItem('yt-player-caption-display-settings'));
      const size=kept.data==='{}' ? 'reset' : JSON.parse(kept.data).fontSizeIncrement;
      if((size==='reset' || Number.isInteger(size)) && Number.isInteger(kept.creation) && !(kept.expiration<=Date.now()))
        return {size,written:kept.creation};
    } catch {}
    return null;
  }
  // The track of the video of the page: the last one its player was seen playing, never one of an ad. A handoff
  // of that video carries it, during an ad and in a follow too.
  let pageTrack=null;
  function seeTrack() {
    const reading=otherTimeline() ? null : pageAudio();
    if(reading?.video) pageTrack=reading;
  }
  // The return's track, before its time: YouTube's player loads its media again for another track, which drops a
  // time set before it. Asked once the page's video is ready; the return then waits until the page's player plays
  // that track on media it has loaded again. True once the time can go on; where YouTube's player has no such track,
  // or has not taken it within the return's limit, ending.track.note is what the page plays.
  function returnTrack(ending,video,late) {
    if(!ending.audio || ending.track?.done) return true;
    if(!ending.track) {
      const before=pageAudio(),src=video.currentSrc;
      if(!before || before.key===ending.audio) {ending.track={done:true};return true;}
      const after=pageAudio(ending.audio);
      if(after?.key!==ending.audio) {ending.track={done:true,note:after};return true;}
      ending.track={video,src};
      return false;
    }
    const now=pageAudio();
    if(now?.key===ending.audio && (video!==ending.track.video || video.currentSrc!==ending.track.src)) {
      ending.track={done:true};
      return true;
    }
    if(!late) return false;
    ending.track={done:true,note:now?.key===ending.audio ? null : now};
    return true;
  }
  function restorePlayback() {
    watchStall();
    if (!pendingReturn) return;
    if (active || pendingReturn.video!==LuxAcris.videoId(location.href)) {
      pendingReturn=null;return;
    }
    // An ad plays first: the time limit starts after it.
    if(otherTimeline()) {restoreSince=Date.now();return;}
    const video=document.querySelector('#movie_player video.html5-main-video');
    const late=Date.now()-restoreSince>=RESTORE_LIMIT;
    if(!video || video.readyState<1) {if(late) reloadAt(pendingReturn);return;}
    // A live stream has no time to return to: the page's player goes on at its own.
    if(video.duration===Infinity) {finishRestore(video,'');return;}
    if(!Number.isFinite(video.duration)) {if(late) reloadAt(pendingReturn);return;}
    // The player's mark can go before the video's own metadata arrives.
    if(pendingReturn.duration && Math.abs(video.duration-pendingReturn.duration)>Math.max(10,pendingReturn.duration*.02)) {
      if(late) reloadAt(pendingReturn);
      return;
    }
    if(!returnTrack(pendingReturn,video,late)) return;
    try {video.currentTime=pendingReturn.position || 0;video.playbackRate=pendingReturn.speed || 1;} catch {return;}
    if(!pendingReturn.paused) watching={video,playback:pendingReturn,since:Date.now()};
    finishRestore(video,' where the desktop player was');
  }
  // The return's end: applied, the page's own time is the truth from here (pendingReturn goes); then paused
  // as the desktop player was, or playing once the page's video plays, or paused there where the browser
  // refuses the play.
  function finishRestore(video,where) {
    const ending=pendingReturn,done=`Browser playback restored${where}`,kept=ending.track?.note;
    // Where YouTube's player did not take the track played: what the page plays.
    const track=kept ? `The page plays ${kept.name || 'another track'}, not the track you heard.` : '';
    pendingReturn=null;
    if(ending.paused) {video.pause();say(ending,`${done}, paused.`,track);return;}
    video.play().then(()=>say(ending,`${done}.`,track),
      ()=>say(ending,`${done}.`,[track,'Press play in the page to go on.'].filter(Boolean).join(' ')));
  }
  // After the restore: in error, or still at the restored time STALL_LIMIT later while not paused,
  // the page reloads at that time. A pause, a second of play, a seek either way or the switch ends
  // the watch.
  function watchStall() {
    if(!watching) return;
    const {video,playback,since}=watching;
    if(active || playback.video!==LuxAcris.videoId(location.href) || otherTimeline()) {watching=null;return;}
    if(video.error) {reloadAt(playback);return;}
    if(video.paused || Math.abs(video.currentTime-(playback.position || 0))>=1) {watching=null;return;}
    if(Date.now()-since>=STALL_LIMIT) reloadAt(playback);
  }
  // Once: the reloaded page starts with nothing to restore.
  function reloadAt(playback) {
    pendingReturn=null;watching=null;
    const position=Math.floor(playback.position || 0);
    const url=new URL(location.href);
    url.searchParams.delete('start');
    url.searchParams.set('t',`${position}s`);
    if(playback.paused) try {sessionStorage.setItem('luxacris-paused',playback.video);} catch {}
    render(`The page's video did not play. Reloading the page at ${LuxAcris.clock(position)}…`);
    LuxAcris.returnStamp(url.href);
    LuxAcris.reload(url.href);
  }
  async function connect(manual) {
    // When new content actually starts it supersedes the old video's status request.
    if (switching || (manual && busy)) return;
    const videoId = LuxAcris.videoId(location.href);
    if (!videoId) return;
    const operation=++revision;
    const predecessor=manual ? {} : {fromVideo:lastVideo, follow:state?.playId || null};
    destination=null;
    const adMute=pageEnd?.adMute;
    parkTail();pageEnd=null;
    // The time playback came back at, while the restore waits for the page's video or watches it.
    const restoring=pendingReturn?.video===videoId ? pendingReturn : null;
    const watched=watching?.playback.video===videoId ? watching.playback : null;
    pendingReturn=null;
    busy = true;
    switching = true;
    suppress = true;
    const browserVideo = mainVideo(), sounding=mediaSound.sample();
    const other = otherTimeline();
    // A finished browser video hands off as YouTube's replay would: from the
    // start and playing, not parked on the final frame.
    const ended = manual && !other && !!browserVideo?.ended;
    // While the restore waits (an ad first too), the time, speed and play state playback came back with;
    // else the page video's own measured time (including zero),
    // or the watched restore's; else the address's.
    const waited = manual && !ended ? restoring : null;
    const visit = currentVisit();
    const own = other ? null : pageTime(visit,browserVideo,manual);
    // Within the 7 days the player takes (a long-running live stream's timeline can pass them).
    const position = Math.min(604800, Math.max(0, ended ? 0 : waited ? waited.position || 0 :
      own ?? (manual && !other ? watched?.position : null) ?? LuxAcris.timestamp(location.href)));
    const speed = manual ? Math.min(4, Math.max(0.25, (waited ? waited.speed : browserVideo?.playbackRate) || 1))
      : (state?.speed || 1);
    const paused = waited ? !!waited.paused : manual && !other && !ended ? !!browserVideo?.paused : false;
    // The switch also carries the page's sound: the main player's volume (as YouTube's player holds it, in the
    // player's scale, as a slider change sends it) and mute; never a preview's. A video that follows keeps the
    // player's own unless the viewer changed mute during an ad.
    const page=manual && browserVideo ? ui.youtubeSound() : null;
    const sound = page ? {volume:LuxAcris.playerVolume(page.level/100), muted:page.muted}
      : typeof adMute==='boolean' ? {muted:adMute} : {};
    seeTrack();
    const audio = pageTrack?.video===videoId ? pageTrack.key : '';
    // The captions as YouTube showed them, at the viewer's own switch only: the player keeps its own for a video
    // that follows or another one opened while it plays (the page's player is held then).
    const captions = manual && pageTrack?.video===videoId ? pageTrack.captions : null;
    const caption = captionChoice();
    hold();
    render("Connecting to the desktop player…");
    const language=document.documentElement.lang || navigator.language || 'en';
    const sent=Date.now();
    const pageStart=!!(ended || waited || watched || visit.picked || visit.arrival);
    const response = await send({type: "connect", url: location.href, position, speed, paused, language, pageStart, ...predecessor,
      ...sound, ...(audio ? {audio} : {}), ...(captions ? {captions} : {}), ...(caption ? {caption} : {}),
      placeHidden: overlay.hidesPlace()});
    if(response) response.receivedAt=(sent+Date.now())/2;
    if(operation!==revision || suspended) return;
    busy = false;
    switching = false;
    if (response?.ok) {
      if(visit===currentVisit() && LuxAcris.timestamp(location.href,null)!==null) {
        // Only a used flag goes into this history entry, alongside YouTube's own state.
        try {history.replaceState({...history.state,luxacrisTimestampUsed:true},'');} catch {}
      }
      active = true;
      lastVideo = videoId;playbackVisit=visit;
      state = response;
      if(response.audible) mediaSound.remember(response.video,sounding);
      lastNotice = response.notice?.id;   // a restart before this connection is old news
      lastUnplaced = response.unplaced?.id;
      inPageOff = response.inPageOff || null;
      syncOverlay();
      showSound(response);
      olderNotice=response.older || '';
      if(inPageOff) render(inPageOff.tip);        // the video plays in a detached window: why
      else if(loaded(response)) render('Connected to the desktop player.');
      else render('Opening video in the desktop player…','opening');
    } else {
      active = false;
      release(response?.released ? false : "previous");     // released: nothing of the player's is the page's
      state={video:videoId,error:response?.error || "Connection failed."};
      render(state.error,null,response?.cannotPlay===true,visit);
    }
  }
  async function poll() {
    if (!active || busy) return;
    const operation=revision, controls=controlRevision, asked=currentVisit();
    busy = true;
    // Metadata is re-sent only when its revision changes; otherwise the
    // reply omits it and the cached copy is kept.
    const known=Number.isInteger(state?.metaRevision) ? state.metaRevision : undefined;
    const sent=Date.now();
    const response = withMenu(withMeta(await send({type: "status", ...revisionsHeld(), ...nextHeld()}), known));
    // The player read its position about halfway through the round trip.
    if(response) response.receivedAt=(sent+Date.now())/2;
    if(operation!==revision || suspended) return;
    busy = false;
    if(controls!==controlRevision) return;
    if (!response?.ok || response.error) {
      // A busy player keeps the session (LuxAcris.sessionEnds): the next tick asks again.
      if(!LuxAcris.sessionEnds(response)) return;
      active = false;
      syncTransport();
      ++revision;
      ui.close();
      release(!response?.released,response?.ok && response.video===state?.video ? response : state,
        response?.error || "Player disconnected.",response?.cannotPlay===true,asked);
      return;
    }
    state = response;
    inPageOff = response.inPageOff || null;
    ui.received(response);
    // A replacement native port has its own watcher. Reassert the page's claim where the player dropped it since the
    // last status; one it never took (a worker that refused it) is not asked again at each status.
    const claim=JSON.stringify([state.playId,state.mediaButtons]);
    if('mediaButtons' in state && claim!==heldTransport && claim!==lastTransport) lastTransport='';
    heldTransport=claim;
    confirmLoad(response);
    // The player restarted its renderer (a display-driver reset or an mpv crash): say so once.
    const notice = state.notice && state.notice.id !== lastNotice ? state.notice.text : undefined;
    if (state.notice) lastNotice = state.notice.id;
    // The picture found no place over the page and the video plays on in the player's own window: say why once.
    const unplaced = state.unplaced && state.unplaced.id !== lastUnplaced ? state.unplaced.text : undefined;
    if (state.unplaced) lastUnplaced = state.unplaced.id;
    if (!state.loading && state.video && state.video !== lastVideo) {
      active = false;
      release();
      ui.close();
      render("Another video was opened in the desktop player. Turn on the switch to play this one there.");
      return;
    }
    syncPageEnd();
    // Settings the player cannot save (its Warning): shown when it is new to this page, until the page is in view
    // with its player there to hold the note.
    const settings = state.settingsWarning !== settingsShown ? state.settingsWarning : undefined;
    if (document.visibilityState !== 'hidden' && document.querySelector('#movie_player'))
      settingsShown = state.settingsWarning;
    render([notice, unplaced, settings].filter(Boolean).join(' ') || undefined);
  }
  // The player's sound (a reply's volume and mute: the viewer's latest, from the page or the player's window) shown
  // on YouTube's controls where the picture takes them in the page (player-controls.js, showSound): at a switch, a
  // video that follows, a session restored while its video plays; not once the desktop video finished (the end tail,
  // the next video the page plays, before it, an ad), where the controls are the page player's own.
  function showSound(reply) {
    if(reply.mode==='attached' && !pageEnd && Number.isFinite(reply.volume) && typeof reply.muted==='boolean')
      ui.showSound(reply.volume,reply.muted);
  }
  // `byKey`: the value a key left, changed or not (YouTube's own Up, Down and M, the page's < and >): the player says
  // it on the picture, as its own key's (BrowserBridge); one the mouse set it does not.
  async function control(type, value, shows, byKey=false) {
    // A step goes as a step only where the worker says the way to the player takes steps (`carriesSteps`, from the
    // player's own word); under an earlier worker or player, which take only times, as a time from the page's clock.
    if((type==='seekBy' || type==='mediaSeekBy') && !state.carriesSteps)
      [type,value]=[type==='seekBy' ? 'seek' : 'mediaSeek',
        Math.max(0,Math.min(state.duration || 604800,604800,LuxAcris.livePosition(state)+value))];
    const request=type, mediaKey=['mediaPause','mediaSeek','mediaSeekBy'].includes(type);
    if(mediaKey) type={mediaPause:'pause',mediaSeek:'seek',mediaSeekBy:'seekBy'}[type];
    const video=mediaKey ? state.video : LuxAcris.videoId(location.href);
    const view=pageView();
    if(type==='mute' && view.siteAd) {pageEnd.adMute=value;return;}
    if(type==='mode' && view.phase==='off') {
      const response=await send({type:'preference',value});
      if(response?.ok) {preferredMode=value;if(state) state.mode=value;render();}
      return;
    }
    // The player checks readiness when it receives the command. The last status can predate the load.
    if (!view.state && !mediaKey) return;
    if(view.state && pageEnd && (type==='pause' && value===false || type==='seek' || type==='key' && value==='start_over'))
      replayPage(type==='seek' ? value : 0);
    if(type==='signin') {
      if(signinRequest===revision) return;
      signinRequest=revision;
    }
    const operation=revision, change=++controlRevision;
    // An HDR output change and a forwarded key ('display', 'key') have no optimistic view: the
    // reply says what they did.
    const optimistic=!['display','key','seekBy','preset','page','signin','preview'].includes(type);
    const property=({pause:'paused',seek:'position',mute:'muted'})[type] || type;
    const previous=state[property];
    // The clock continues from where it shows now (LuxAcris.livePosition), not from the last status.
    if(['pause','seek','speed'].includes(type)) {state.position=LuxAcris.livePosition(state);state.receivedAt=Date.now();}
    // Post-processing changes are partial; merge them for the optimistic view.
    if(optimistic) {
      lastEdit.set(property,change);
      state[property]=type==='picture' ? {...previous,...value} : value;
    }
    if(type==='picture') state.compare=false;
    render();
    // The reply leaves out the metadata and menu the page holds: a held key's repeats stay light.
    const response = await send({type:request, video, value, ...(byKey ? {byKey:true} : {}),
      ...(mediaKey ? {playId:state.playId} : {}), ...revisionsHeld(shows)});
    if(type==='signin' && signinRequest===operation) signinRequest=null;
    if(operation!==revision || (!mediaKey && video!==LuxAcris.videoId(location.href)) || suspended) return;
    ui.received(response);
    // Every reply says which page each of the player's is now: a copy held here counts by it (or by none).
    if(response?.ok) state.pageRevisions=response.pageRevisions;
    confirmLoad(response);
    if(type==='signin') {
      if(typeof response?.signedIn==='boolean') state.signedIn=response.signedIn;
      state.signinIssue=response?.signinIssue ?? (response?.ok ? null :
        {value:'Request failed',tip:response?.error || "Player disconnected."});
      render();
    } else if (!response?.ok) {
      if(lastEdit.get(property)===change) state[property]=response?.[property] ?? previous;
      render(response?.error || "Player disconnected.",response?.loading ? 'opening' : null);
    } else if(!optimistic) {
      // What a key or an HDR output change can have changed (not the position: the reply was read
      // before a seek's frame); the next status brings the rest.
      for(const key of ['muted','compare','subtitle','subtitleDelay','info','picture','pictureSummary','menuRows'])
        if(key in response) state[key]=response[key];
      // A step's: where the viewer is going, the player's target.
      if(type==='seekBy' && 'position' in response) Object.assign(state,{position:response.position,seeking:response.seeking,receivedAt:Date.now()});
      if('menu' in response) for(const key of MENU) state[key]=response[key];
      render();
    }
    if(response?.ok && type==='mode') {
      preferredMode=value;lastFrame='';syncOverlay();
      showSound(response);
    }
    return response;
  }
  // Timestamp links in descriptions/comments must seek the player that owns
  // playback. Modified clicks and links to other videos retain browser behavior, and so does a
  // click a page script makes (LuxAcris.trusted).
  document.addEventListener('click',event=>{
    if(!LuxAcris.trusted(event) || event.defaultPrevented ||event.button!==0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
       !pageView().state) return;
    const link=event.target.closest('a[href]');
    if(!link || link.hasAttribute('download') || (link.target && link.target!=='_self')) return;
    const url=new URL(link.href,location.href);
    if(LuxAcris.videoId(url.href)!==state.video || (!url.searchParams.has('t') && !url.searchParams.has('start'))) return;
    const stamp=url.searchParams.get('t') || url.searchParams.get('start');
    if(!stamp || !/^(?:\d+(?:\.\d+)?|(?=\d)(?:\d+h)?(?:\d+m)?(?:\d+s)?)$/.test(stamp)) return;
    event.preventDefault();event.stopImmediatePropagation();
    ui.close();
    ui.seekTo(Math.min(state.duration || 604800,LuxAcris.timestamp(url.href)));
  },true);
  // Geometry is sent when it changes, plus a heartbeat well inside the native
  // side's 2 s staleness limit. A single in-flight update bounds queue growth
  // during a slow native reply; a change meanwhile is sent right after it.
  async function syncOverlay(forceHidden=false, queued=false) {
    if(overlayBusy) {overlayQueued=true;overlayForce||=forceHidden;return;}
    if(!queued && (!active || state?.mode!=='attached')) return;
    const countdown=pageEnd && document.querySelector('#movie_player.countdown-running');
    const frame=overlay.frame(!siteAd() && !countdown && !(pageEnd && pageWaits()) && !forceHidden && active && !navigating && !suspended && state?.video===LuxAcris.videoId(location.href));
    // Focus is added by the worker, so a focus change must defeat deduplication.
    const key=JSON.stringify([revision,document.hasFocus(),frame]);
    if(key===lastFrame && Date.now()-lastOverlay<OVERLAY_HEARTBEAT) return;
    overlayBusy=true;lastFrame=key;lastOverlay=Date.now();
    let reply;
    try { reply=await send({type:'overlay',value:frame,pageFocus:document.hasFocus()}); }
    finally {overlayBusy=false;}
    // Firefox: the player did not take this place, read before its window moved: read it again.
    if(reply?.readAgain) {lastFrame='';scheduleOverlay();}
    if(overlayQueued) {
      const force=overlayForce;overlayQueued=overlayForce=false;
      syncOverlay(force,force);
    }
  }
  // Scroll, resize and DOM churn are coalesced to one layout read per frame.
  const nextFrame=globalThis.requestAnimationFrame?.bind(globalThis) || (fn=>setTimeout(fn,16));
  function scheduleOverlay() {
    if(overlayScheduled || !active || state?.mode!=='attached') return;
    overlayScheduled=true;
    nextFrame(()=>{overlayScheduled=false;syncOverlay();});
  }
  for(const event of ['scroll','resize','luxacris-layout'])
    window.addEventListener(event,scheduleOverlay,{capture:true,passive:true});
  // Animation frames stop in hidden tabs; these must reach the native side at once.
  for(const event of ['focus','blur','visibilitychange','fullscreenchange'])
    window.addEventListener(event,()=>syncOverlay(),true);
  // The toolbar popup can change the default location while this page is idle.
  window.addEventListener('focus',async()=>{
    if(active || busy || suspended) return;
    const response=await send({type:'session'});
    if(!active && response?.mode && response.mode!==preferredMode) {preferredMode=response.mode;render();}
  });
  document.addEventListener("play",hold,true);
  document.addEventListener("seeked",hold,true);
  // A page reloaded at a paused video's time holds its main video's first play (not an ad's) unless
  // the user has acted on the page; this script runs once the page is idle, so it may play already.
  function holdReloadedPause(video) {
    if(!pauseOnce || otherTimeline() || !video?.matches?.('video.html5-main-video')) return;
    if(pauseOnce===LuxAcris.videoId(location.href) && !navigator.userActivation?.hasBeenActive) video.pause();
    pauseOnce=null;
  }
  document.addEventListener('play',event=>holdReloadedPause(event.target),true);
  const startedVideo=document.querySelector('#movie_player video.html5-main-video');
  if(startedVideo && !startedVideo.paused) holdReloadedPause(startedVideo);
  document.addEventListener("playing", hold, true);
  document.addEventListener('timeupdate',event=>{if(nextPage()) followPage(event);},true);
  for(const name of ['ended','pause','loadedmetadata','volumechange','error']) document.addEventListener(name,hold,true);
  // Another video: the error the note keeps was about the last one; any other note keeps its time.
  document.addEventListener("yt-navigate-start", () => {
    navigating = true;parkTail();noteOwner=null;render(noteFailed ? '' : undefined);syncOverlay(true);
  });
  document.addEventListener("yt-navigate-finish", () => { navigating = false;render();if(active) tick(); });
  document.addEventListener('visibilitychange',event=>{if(pageEnd) followPage(event);});
  chrome.runtime.onMessage.addListener(message => {
    if(message.type==='playback' && active && state?.playId===message.playId && state.video===message.video) {
      if('track' in message) {
        if(desktopTransport() && ['previous','next'].includes(message.track))
          trackButton(message.track)?.click();
        return;
      }
      ++controlRevision; // a status already in flight predates this playback change
      Object.assign(state,{end:message.end,endNote:message.endNote,position:message.position,seeking:false});
      if(message.end) Object.assign(state,{loaded:true,loading:false,paused:true});
      syncPageEnd();render();syncOverlay();
    }
    if (message.type === "released") {
      ++revision;
      busy=false;switching=false;pendingReturn=null;
      active = false;
      release();
      ui.close();
      render("Playback moved to another tab.");
    }
  });
  async function tick() {
    if(suspended) return;
    seeTrack();
    restorePlayback();
    mount();
    hold();
    syncTransport();
    syncOverlay();
    if(active) ui.clock();     // the clock runs between the once-a-second statuses
    if (busy || navigating) return;
    const video = LuxAcris.videoId(location.href);
    if(active) suppress=true;
    if (active && state && video && currentVisit()!==playbackVisit && currentVisit()!==destination?.visit && !pageEnd)
      return connect(false);
    if (active && Date.now() - lastPoll >= 1000) {
      lastPoll = Date.now();
      return poll();
    }
    if (!active && (!restored || video !== lastSeen)) render();
    lastSeen = video;
  }
  let timer=setInterval(tick,200);
  window.addEventListener("pagehide", () => {
    syncOverlay(true);
    if(active && state?.mediaControls && state.playId)
      send({type:'transport',playId:state.playId,video:state.video,value:[]});
    suspended=true;++revision;active=false;busy=false;switching=false;pendingReturn=null;noteOwner=null;
    clearInterval(timer);observer.disconnect();release();render();
  });
  window.addEventListener('pageshow',event=>{
    if(!event.persisted) return;
    suspended=false;navigating=false;
    observer.observe(document.documentElement,mutations);
    timer=setInterval(tick,200);
    restoreSession();
  });
  async function restoreSession() {
    const operation=revision, visit=currentVisit();
    const response=await send({type:'session'});
    if(operation!==revision || suspended) return;
    restored = true;
    preferredMode=response?.mode || preferredMode;
    inPageOff=response?.inPageOff || null;
    if (response?.active) {
      const sounding=mediaSound.sample();
      active = true;
      suppress = true;
      hold();
      const sent=Date.now();
      const known=Number.isInteger(state?.metaRevision) ? state.metaRevision : undefined;
      const current = withMenu(withMeta(await send({type: "status", ...revisionsHeld()}), known));
      if(operation!==revision || suspended) return;
      if (current?.ok && !current.error) {
        state = current;
        if(current.audible) mediaSound.remember(current.video,sounding);
        state.receivedAt=(sent+Date.now())/2;
        lastVideo = current.video;
        playbackVisit=current.video===LuxAcris.videoId(location.href) ? visit : null;
        if(currentVisit().arrival) return connect(false);
        lastNotice = current.notice?.id;
        confirmLoad(current);syncPageEnd();
        showSound(current);
        render();
      } else if(!LuxAcris.sessionEnds(current)) {
        // A busy player: the session stays the worker's, and the page asks again in a second.
        active=false;
        setTimeout(()=>{if(operation===revision && !suspended) restoreSession();},1000);
      } else { active = false; release(); render(current?.error,null,current?.cannotPlay===true,visit); }
    } else render();
  }
  restoreSession();
  render();
}
