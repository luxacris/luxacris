// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {JSDOM} = require('jsdom');
const read = name => fs.readFileSync(`edge-extension/${name}`, 'utf8');
const URL_A = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ';
const URL_B = 'https://www.youtube.com/watch?v=Ab3_dE5-gH7';
const settle = () => new Promise(resolve => setImmediate(resolve));

test('chapters mark boundaries, preview titles and seek without changing pause or speed',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,duration:100,paused:true,speed:1.5,
    chapters:[{start:0,end:40,title:'Intro'},{start:40,end:100,title:'Main <topic>'}]});
  p.el('connect').click();await settle();
  const d=p.w.document,button=d.querySelector('.luxacris-chapter-button'),bar=d.querySelector('.luxacris-timeline');
  assert.equal(button.hidden,false);assert.match(button.textContent,/Main <topic>/);
  assert.equal(d.querySelectorAll('.luxacris-chapter-marker').length,1);
  assert.equal(d.querySelector('.luxacris-chapter-marker').style.left,'40%');
  bar.getBoundingClientRect=()=>({left:0,top:400,width:1000});
  d.querySelector('#movie_player').getBoundingClientRect=()=>({left:0,width:1000,bottom:450});
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{clientX:200,bubbles:true}));
  assert.equal(d.querySelector('.luxacris-preview-chapter').textContent,'Intro');
  assert.equal(d.querySelector('.luxacris-preview-time').textContent,'0:20');
  button.click();
  assert.equal(d.querySelector('.luxacris-menu').hidden,false);
  assert.equal(button.getAttribute('aria-expanded'),'true');
  assert.equal(d.activeElement.dataset.chapter,'40');
  const before=p.calls.length;
  d.querySelector('[data-chapter="0"]').click();await settle();
  assert.equal(p.calls.slice(before).filter(m=>m.type==='seek').length,1);
  assert.equal(p.calls.findLast(m=>m.type==='seek').value,0);
  assert.equal(p.calls.slice(before).some(m=>['pause','speed'].includes(m.type)),false);
  assert.equal(d.querySelector('.luxacris-menu').hidden,true);
  assert.equal(d.activeElement,button);
  button.click();button.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert.equal(d.querySelector('.luxacris-menu').hidden,true);
  p.el('back').click();await settle();
  assert.equal(button.hidden,true);assert.equal(d.querySelectorAll('.luxacris-chapter-marker').length,0);
  p.dom.window.close();
});

test('timestamp links seek current native video; modifiers, other videos and off mode stay native',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  const link=p.w.document.createElement('a');p.w.document.body.append(link);
  const click=(href,options={})=>{
    link.href=href;
    const event=new p.w.MouseEvent('click',{bubbles:true,cancelable:true,...options});
    // Prevent jsdom navigation after our capture handler has had its turn.
    link.onclick=e=>e.preventDefault();
    link.dispatchEvent(event);
  };
  let count=p.calls.filter(m=>m.type==='seek').length;
  p.w.document.querySelector('.ytp-settings-button').click();
  click(URL_A+'&t=1m15s');await settle();
  assert.equal(p.w.document.querySelector('.luxacris-menu').hidden,true);
  assert.equal(p.calls.findLast(m=>m.type==='seek').value,75);
  assert.equal(p.calls.filter(m=>m.type==='seek').length,++count);
  for(const [href,options] of [[URL_A+'&t=20s',{ctrlKey:true}],[URL_B+'&t=20s',{}],[URL_A,{}],[URL_A+'&t=bad',{}]]) click(href,options);
  await settle();assert.equal(p.calls.filter(m=>m.type==='seek').length,count);
  p.el('back').click();await settle();click(URL_A+'&t=20s');await settle();
  assert.equal(p.calls.filter(m=>m.type==='seek').length,count);
  p.dom.window.close();
});

test('chapter UI is removed on navigation and absent for videos without chapters',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  assert.equal(p.w.document.querySelector('.luxacris-chapter-button').hidden,true);
  p.el('back').click();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,duration:100,
    chapters:[{start:0,end:100,title:'Old chapter'}]});
  p.el('connect').click();await settle();p.w.document.querySelector('.luxacris-chapter-button').click();
  p.w.history.pushState({},'',URL_B);
  p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,chapters:[]});
  await p.tick();await settle();
  assert.equal(p.w.document.querySelector('.luxacris-chapter-button').hidden,true);
  assert.equal(p.w.document.querySelector('.luxacris-menu').hidden,true);
  p.dom.window.close();
});

function hostPermitted(host) {
  return JSON.parse(read('manifest.json')).host_permissions.some(pattern=>{
    const allowed=new URL(pattern.replace('*.','wildcard.')).hostname;
    return allowed.startsWith('wildcard.') ? host.endsWith(allowed.slice(8)) || host===allowed.slice(9) : host===allowed;
  });
}

// The background scripts Firefox's manifest loads before background.js: the ones its importScripts line names
// (scripts/build_firefox_extension.py reads the same line).
function backgroundScripts() {
  const line=/importScripts\(([^)]*)\)/.exec(read('background.js'));
  return [...line[1].matchAll(/"([^"]+)"/g)].map(m=>m[1]);
}
// Runs background.js as Chrome does (a service worker: importScripts) or as Firefox does (its manifest's
// background scripts in order, no importScripts, a moz-extension address).
function runBackground(context, firefox) {
  if(firefox) for(const name of backgroundScripts()) vm.runInContext(read(name),context);
  else context.importScripts = (...names) => names.forEach(name => vm.runInContext(read(name),context));
  vm.runInContext(read('background.js'),context);
}

function background(options={}) {
  const storage = {}, local = {}, writes = [];
  const messages = [];
  let jar = [];
  const released = [];
  let listener, nativeListener, disconnectListener, silent=false;
  // A current host's reply: its status says In the page can run in this browser (inPage).
  let response = {ok:true,protocol:7,inPage:true,loaded:true,video:'aqz-KE-bpKQ',position:42,speed:1.5};
  let focused=true,tabActive=true,disconnects=0;
  const cookieQueries=[];
  // The optional cookies permission, given unless a test takes it back.
  const apis=new Set(['cookies', ...(options.firefox ? ['websiteContent','authenticationInfo'] : [])]), removed=[];
  let onRemoved=null,onInstalled=null,tabRemoved,tabUpdated,onAlarm,onRead=null,onLocalGet=null;
  const grants=[];
  // The browser's alarms: the one the worker keeps while an Off is owed, and its period.
  const alarms=new Map();
  const chrome = {
    alarms:{create:async(name,info)=>{alarms.set(name,info);},clear:async name=>alarms.delete(name),
      onAlarm:{addListener(fn){onAlarm=fn;}}},
    permissions:{contains:async q=>[...(q.permissions||[]), ...(q.data_collection||[])].every(p=>apis.has(p)),
      // As the browser does, giving back what it holds fires onRemoved.
      remove:async q=>{const parts=[...q.permissions,...(q.data_collection||[])],held=parts.filter(p=>apis.has(p));
        removed.push(...parts);parts.forEach(p=>apis.delete(p));
        if(held.length) onRemoved?.({permissions:q.permissions.filter(p=>held.includes(p)),origins:[],
          ...(q.data_collection ? {data_collection:q.data_collection.filter(p=>held.includes(p))} : {})});
        return true;},
      onAdded:{addListener(){}},onRemoved:{addListener(fn){onRemoved=fn;}}},
    storage:{session:{get:async()=>({...storage}),set:async obj=>Object.assign(storage,obj),remove:async keys=>{
      for(const key of Array.isArray(keys)?keys:[keys]) delete storage[key];
    }},local:{get:async keys=>{onLocalGet?.(keys);return {...local};},set:async obj=>{writes.push(JSON.parse(JSON.stringify(obj)));Object.assign(local,obj);},
      remove:async key=>{delete local[key];}}},
    cookies:{getAllCookieStores:async()=>[{id:'0',tabIds:[2]},{id:'1',tabIds:[1]}],
      // Like Chrome: only cookies whose domain the manifest grants host permission for.
      getAll:async query=>{
        // Firefox with first-party isolation: the first party must be named.
        if(options.firstParty && query.firstPartyDomain===undefined)
          throw new Error("First-Party Isolation is enabled, but the required 'firstPartyDomain' attribute was not set.");
        cookieQueries.push(query);
        onRead?.();
        return jar.filter(c=>c.storeId===query.storeId && hostPermitted(c.domain.replace(/^\./,'')));
      }},
    tabs:{get:async()=>({active:tabActive,windowId:1,url:URL_A}),sendMessage:async(id,msg)=>released.push([id,msg]),onRemoved:{addListener(fn){tabRemoved=fn;}},onUpdated:{addListener(fn){tabUpdated=fn;}}},
    windows:{get:async()=>({focused,state:'normal'})},
    runtime:{getURL:path=>(options.firefox ? 'moz-extension://uuid/' : 'chrome-extension://id/')+path,
      getManifest:()=>({version:'1.0.1'}),
      onMessage:{addListener(fn){listener=fn}},onInstalled:{addListener(fn){onInstalled=fn;}},connectNative(){return {
      onMessage:{addListener(fn){nativeListener=fn}},onDisconnect:{addListener(fn){disconnectListener=fn}},
      disconnect(){disconnects++;},
      postMessage(msg){messages.push(msg);grants.push(apis.has('cookies'));if(!silent) queueMicrotask(()=>nativeListener({...(typeof response==='function' ? response(msg) : response),requestId:msg.requestId}))}
    }}}
  };
  // The extension's folder: its manifest now (options.folder; the loaded one's version by default).
  const fetch=async url=>{
    assert.equal(url,chrome.runtime.getURL('manifest.json'));
    if(options.folder===null) throw new TypeError('Failed to fetch');      // the installer replacing the folder
    return {json:async()=>({version:options.folder ?? '1.0.1'})};
  };
  const context = vm.createContext({chrome,URL,setTimeout,clearTimeout,console,crypto:require('node:crypto'),fetch});
  runBackground(context, options.firefox);
  return {storage,local,writes,tabRemoved,tabUpdated,setJar:j=>jar=j,messages,cookieQueries,apis,removed,permissionRemoved:change=>onRemoved(change),
    alarms,alarm:name=>onAlarm({name}),onCookieRead:fn=>onRead=fn,onLocalGet:fn=>onLocalGet=fn,grants,restart:()=>runBackground(vm.createContext({chrome,URL,setTimeout,clearTimeout,console,
      crypto:require('node:crypto'),fetch}),options.firefox),
    push:msg=>nativeListener(msg),runtime:chrome.runtime,silence:(s=true)=>silent=s,closePort:p=>disconnectListener(p),installed:(reason='update')=>onInstalled({reason}),released,disconnects:()=>disconnects,setResponse:r=>response=typeof r==='function' ? msg=>({protocol:7,inPage:true,...r(msg)}) : {protocol:7,inPage:true,...r},setFocus:(f,a=true)=>{focused=f;tabActive=a;},
    send:(msg,id=1,url=URL_A,frameId=0,tab={})=>new Promise(resolve=>listener(msg,{tab:{id,...tab},url,frameId},resolve)),
    sendAs:(msg,sender)=>new Promise(resolve=>listener(msg,sender,resolve))};
}

test('the seek preview loads storyboard sheets from YouTube\'s image host over HTTPS only',()=>{
  const context=vm.createContext({URL});
  vm.runInContext(read('shared.js'),context);
  const ok=context.LuxAcris.storyboardUrl;
  for(const url of ['https://i.ytimg.com/sb/abc/0.jpg','https://i9.ytimg.com/sb/x/M0.jpg','https://ytimg.com/x.jpg',
    'https://i.ytimg.com:443/x.jpg']) assert.equal(ok(url),true,url);
  for(const url of ['http://i.ytimg.com/x.jpg','https://u@i.ytimg.com/x.jpg','https://u:p@i.ytimg.com/x.jpg',
    'https://i.ytimg.com:8443/x.jpg','https://evilytimg.com/x.jpg','https://i.ytimg.com.evil.test/x.jpg',
    'https://ytimg.com@evil.test/x.jpg','https://i.ytimg.com/'+'a'.repeat(2048),'javascript:alert(1)','data:image/png,x',
    'not a url',null]) assert.equal(ok(url),false,String(url));
  assert.match(read('seek-preview.js'),/if\(url && LuxAcris\.storyboardUrl\(url\)\)/);
});

test('worker validates sender and URL before reaching the native host',async()=>{
  const b=background();
  assert.equal((await b.send({type:'connect',url:URL_A},1,'https://evil.test')).ok,false);
  assert.equal((await b.send({type:'connect',url:URL_B})).ok,false);
  assert.equal((await b.send({type:'connect',url:URL_A},1,URL_A,1)).ok,false);
  assert.equal(b.messages.length,0);
});

for(const firefox of [false,true]) test(`a video opened in the same page is the tab's, though the sender keeps the first address (${firefox?'Firefox':'Chromium'})`,async()=>{
  // Both browsers: sender.url stays the address the page had first (URL_A) after YouTube's own
  // navigation to URL_B (history.pushState); the tab has the current one.
  const b=background({firefox});
  const moved=msg=>b.send(msg,1,URL_A,0,{url:URL_B});
  b.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7'});
  assert.equal((await moved({type:'connect',url:URL_B,position:0,speed:1})).ok,true);
  assert.equal(b.messages.at(-1).action,'open');
  assert.equal(b.messages.at(-1).url,URL_B);
  assert.equal(b.storage.ownerVideo,'Ab3_dE5-gH7');
  assert.equal((await moved({type:'pause',video:'Ab3_dE5-gH7',value:true})).ok,true);
  assert.equal(b.messages.at(-1).action,'pause');
  // The video the page has left is not this tab's any more.
  const sent=b.messages.length;
  assert.equal((await moved({type:'connect',url:URL_A})).ok,false);
  assert.equal((await moved({type:'pause',video:'aqz-KE-bpKQ',value:true})).ok,false);
  assert.equal(b.messages.length,sent);
  // Only the top frame takes its tab's address, and a tab no longer on YouTube controls nothing.
  assert.equal((await b.send({type:'connect',url:URL_B},1,URL_A,1,{url:URL_B})).ok,false);
  assert.equal((await b.send({type:'connect',url:URL_A},1,URL_A,0,{url:'https://evil.test/watch?v=aqz-KE-bpKQ'})).ok,false);
  assert.equal(b.messages.length,sent);
  // The owner tab, gone to another site: its sender still names YouTube, its tab does not.
  const left=msg=>b.send(msg,1,URL_A,0,{url:'https://evil.test/'});
  for(const type of ['session','status','disconnect']){
    const reply=await left({type,video:'Ab3_dE5-gH7'});
    assert.equal(reply.ok,false,type);
    assert.match(reply.error,/^Only a YouTube tab/,type);
  }
  assert.equal(b.messages.length,sent);
  // A frame other than the top one never takes its tab's address.
  assert.equal((await b.send({type:'pause',video:'Ab3_dE5-gH7',value:true},1,URL_A,1,{url:URL_B})).ok,false);
  assert.equal(b.messages.length,sent);
});

test('only one tab owns playback; failed handoff preserves its owner',async()=>{
  const b=background();
  assert.equal((await b.send({type:'connect',url:URL_A,position:42,speed:1.5})).ok,true);
  assert.equal(b.storage.ownerTab,1);
  assert.equal((await b.send({type:'pause',video:'aqz-KE-bpKQ',value:true},2)).released,true);
  b.setResponse({ok:false,error:'missing host'});
  await b.send({type:'connect',url:URL_B},2,URL_B);
  assert.equal(b.storage.ownerTab,1);
  b.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7'});
  await b.send({type:'connect',url:URL_B},2,URL_B);
  assert.equal(b.storage.ownerTab,2);
  assert.equal(b.released[0][0],1);
});

test('playback changes and following opens belong to the tab and open that requested them',async()=>{
  const b=background(),a='a'.repeat(32),c='c'.repeat(32),video='aqz-KE-bpKQ';
  b.setResponse({ok:true,loaded:true,video,playId:a});await b.send({type:'connect',url:URL_A});
  b.push({playback:{playId:a,video,end:'finished'}});await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(b.released)),[[1,{type:'playback',playId:a,video,end:'finished'}]]);
  b.setResponse({ok:true,loaded:true,video,playId:c});await b.send({type:'connect',url:URL_A},2);
  const count=b.released.length,sent=b.messages.length;
  b.push({playback:{playId:a,video,end:'finished'}});await settle();
  assert.equal(b.released.length,count);
  assert.equal((await b.send({type:'connect',url:URL_B,fromVideo:video,follow:a},1,URL_B)).released,true);
  assert.equal(b.messages.length,sent);
  assert.equal((await b.send({type:'connect',url:URL_B,fromVideo:video,follow:c},2,URL_B)).ok,true);
  assert.equal(b.messages.at(-1).follow,c);
});

test('the page\'s statuses say what YouTube does next, for the playback the tab owns',async()=>{
  const b=background(),a='a'.repeat(32),video='aqz-KE-bpKQ';
  b.setResponse({ok:true,loaded:true,video,playId:a});await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.at(-1).upNext,true,'its open says that the page tells it');
  for(const value of [null,true,false]) {
    await b.send({type:'status',upNext:value});
    assert.deepEqual({...b.messages.at(-1).upNext},{playId:a,value});
  }
  for(const message of [{upNext:'yes'},{}]) {
    await b.send({type:'status',...message});
    assert.equal('upNext' in b.messages.at(-1),false);
  }
});

test('return to browser pauses native playback and clears ownership',async()=>{
  const b=background();
  await b.send({type:'connect',url:URL_A});
  const state=await b.send({type:'disconnect'});
  assert.equal(state.position,42);
  assert.equal(b.storage.ownerTab,undefined);assert.equal('playId' in b.storage,false);
  assert.equal(b.messages.at(-1).action,'release');
  assert.equal(b.messages.at(-1).video,'aqz-KE-bpKQ');
  assert.equal(b.disconnects(),1);
});

// This host gives the player's pages one at a time: a test's reply that carries the whole model ('menu', as an
// older host's status), or pages ('pages'), is answered as this host answers, from the pages it has: every
// page's revision, the rows that lead to the pages (menuRows) and the page the request names, while the tab
// holds another revision of it; a page it does not have is refused when asked for. The pages stay the host's
// until a reply carries others. page()'s options.older: an older host, which sends 'menu' itself.
function currentHost() {
  let model=null;
  const revisions=new Map();
  const revision=text=>{if(!revisions.has(text)) revisions.set(text,revisions.size+1);return revisions.get(text);};
  return (reply,msg)=>{
    if(!reply || typeof reply!=='object' || !reply.ok || ['session','preference'].includes(msg.type)) return reply;
    const {menu,menuRevision:_revision,pages:given,...answer}=reply;
    if(menu) model={...menu};
    if(given) model={...model,...given};
    if(!model) return reply;
    if(msg.type==='page' && !model[msg.value]) return {ok:false,error:'Unsupported menu page.'};
    answer.menuRows={...answer.menuRows};      // a reply's own (the Subtitles page's slider, 'sub_hdr')
    for(const id of ['audio','view','shots','display','sub_second','sub_style','sub_text','sub_delay','sub_mode'])
      if(model[id]) answer.menuRows[id]={title:model[id].title,value:model[id].value};
    answer.pageRevisions=Object.fromEntries(Object.entries(model).map(([id,entry])=>[id,revision(JSON.stringify(entry))]));
    if(typeof msg.page==='string' && model[msg.page] && msg.pageRevision!==answer.pageRevisions[msg.page])
      answer.pages={[msg.page]:{...model[msg.page],revision:answer.pageRevisions[msg.page]}};
    return answer;
  };
}
function page(url=URL_A, options={}) {
  const host=options.older ? reply=>reply : currentHost();
  const dom=new JSDOM(`<html><body><div id="movie_player"><video class="html5-main-video"></video><div class="ytp-right-controls"><button class="ytp-settings-button">Settings</button></div><button class="ytp-play-button">Play</button><div class="ytp-mute-button"><button class="ytp-volume-icon ytp-button"><svg></svg></button></div><div class="ytp-chrome-bottom"><div class="ytp-left-controls"><span class="ytp-time-display"><span class="ytp-time-current">0:03</span> / <span class="ytp-time-duration">0:20</span></span></div><div class="ytp-progress-bar-container"><div class="ytp-progress-bar"><div class="ytp-play-progress"></div></div></div></div><div class="ytp-settings-menu"><div class="ytp-panel-menu">${['Subtitles','Playback speed','Quality'].map(t=>'<div aria-haspopup="true" class="ytp-menuitem">'+t+'</div>').join('')}</div></div></div><button id="like">Like</button></body></html>`,{url,runScripts:'outside-only'});
  const w=dom.window;
  if(options.userAgent) Object.defineProperty(w.navigator,'userAgent',{value:options.userAgent});
  const calls=[];
  const slider=w.document.createElement('div');slider.className='ytp-volume-panel';
  slider.setAttribute('aria-valuenow','100');w.document.querySelector('#movie_player').append(slider);
  let tick,playing=true,sendHook=null,sessionActive=!!options.sessionActive;const listeners=[];
  w.performance.getEntriesByType=kind=>kind==='navigation' ? [{type:options.navigation || 'navigate'}] : [];
  const video=w.document.querySelector('video');
  Object.defineProperty(video,'paused',{get:()=>!playing});
  Object.defineProperty(video,'readyState',{value:1,configurable:true});
  Object.defineProperty(video,'duration',{value:100,configurable:true});
  video.pause=()=>{playing=false;};
  video.play=async()=>{playing=true;};
  video.currentTime=42;
  video.playbackRate=1.5;
  // The current host reports artifact removal (older ones omit it; see the Artifact removal row test).
  let response={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1.5,
    picture:{artifacts:false}};
  w.setInterval=fn=>{tick=fn;return 1;};
  w.clearInterval=()=>{};
  w.chrome={runtime:{id:'test',getURL:path=>(options.firefox?'moz-extension':'chrome-extension')+'://test/'+path,sendMessage:async msg=>{
    calls.push(msg);
    return host(await (sendHook ? sendHook(msg) : msg.type==='session'?{ok:true,active:sessionActive}:{...response}),msg);
  },onMessage:{addListener(fn){listeners.push(fn);}}}};
  w.eval(read('shared.js'));
  // jsdom's events are never isTrusted: here the user's are those a test does not mark as the
  // page's own (`fromPage`), as a real browser tells them apart.
  const pageEvents=new WeakSet();
  const mute=w.document.querySelector('.ytp-mute-button button');
  function siteMute(event) {
    if(pageEvents.has(event) || event.defaultPrevented) return;
    video.muted=!video.muted;
    mute.setAttribute('aria-label',video.muted?'Unmute (m)':'Mute (m)');
  }
  mute.addEventListener('click',siteMute);
  w.document.addEventListener('keydown',event=>{
    if((event.key==='m' || event.code==='KeyM') && !event.ctrlKey && !event.altKey) siteMute(event);
  });
  const browserTrusted=w.LuxAcris.trusted;
  w.LuxAcris.trusted=event=>['play','playing','ended','volumechange'].includes(event.type) || !pageEvents.has(event);
  // YouTube's player as its API gives its sound to page-audio.js (YouTube's world): the level its slider shows, held
  // while muted (the slider shows 0 then), and the mute its button shows (not the video element's, which the
  // end-of-video tail mutes on its own). Read only: a test that has YouTube set its sound gives it setters
  // (youtubeSound).
  const site=w.document.getElementById('movie_player');
  let held=100;
  site.isMuted=()=>/^Unmute/.test(mute.getAttribute('aria-label') || '');
  site.getVolume=()=>{const shown=Number(slider.getAttribute('aria-valuenow'));if(!site.isMuted() || shown) held=shown;return held;};
  w.eval(read('page-audio.js'));
  w.eval(read('seek-preview.js'));
  w.eval(read('player-controls.js'));
  w.eval(read('overlay.js'));
  options.before?.(w);
  w.eval(read('content.js'));
  return {w,video,slider,calls,dom,tick:()=>tick(),playing:()=>playing,browserTrusted,
    fromPage:event=>{pageEvents.add(event);return event;},
    el:id=>w.document.querySelector(({connect:'.luxacris-toggle',back:'.luxacris-toggle',note:'.luxacris-note'})[id]),
    setResponse:r=>response=r,setHook:fn=>sendHook=fn,setSessionActive:v=>sessionActive=v,
    deliver:msg=>listeners.forEach(listener=>listener(msg))};
}

test('handoff only pauses the browser (never mutes it), follows SPA navigation, and restores browser position',async()=>{
  const p=page();
  await settle();
  p.el('connect').click(); await settle();
  assert.equal(p.playing(),false);
  assert.equal(p.video.muted,false);
  assert.equal(p.calls.find(m=>m.type==='connect').position,42);
  assert.equal(p.w.document.getElementById('like').textContent,'Like');
  p.w.history.pushState({},'',URL_B);
  p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:75,duration:100,speed:2,paused:false});
  await p.tick(); await settle();
  const opens=p.calls.filter(m=>m.type==='connect');
  assert.equal(opens.length,2);
  assert.equal(opens[1].position,0); // never carry the previous video's time
  p.el('back').click(); await settle();
  assert.equal(p.video.currentTime,75);
  assert.equal(p.video.playbackRate,2);
  assert.equal(p.video.muted,false);
  assert.equal(p.playing(),true);
  p.dom.window.close();
});

// The host's clock and the browser's media events advance independently.
async function endSession(t,mode='attached',url=URL_A) {
  let now=10000;
  const p=page(url,{before:w=>{w.Date.now=()=>now;}});
  t.after(()=>p.w.close());await settle();
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',duration:104,position:103.9,
    paused:true,ended:false,speed:1,mode,volume:42,playId:'a'.repeat(32)};
  p.setHook(()=>({...host}));
  p.el('connect').click();await settle();
  const plays=[],play=p.video.play;
  p.video.play=async()=>{
    plays.push([p.video.currentTime,p.video.muted]);
    await play();p.video.dispatchEvent(new p.w.Event('play'));
  };
  const poll=async changes=>{Object.assign(host,changes);
    host.end=host.ended?'finished':'';now+=1200;await p.tick();await settle();};
  return {...p,host,poll,plays,player:p.w.document.querySelector('#movie_player')};
}

test('desktop EOF lets the page finish once in silence and follows the address YouTube opens',async t=>{
  for(const mode of ['attached','detached']) await t.test(mode,async t=>{
    const p=await endSession(t,mode);
    await p.poll({position:104,ended:false}); // paused or seeked to the reported duration
    assert.deepEqual(p.plays,[]);assert.equal(p.video.currentTime,42);
    await p.poll({ended:true,position:87});
    assert.equal(p.plays.length,1);const [[start,muted]]=p.plays;
    assert.ok(start>=98 && start<100);assert.equal(muted,true);assert.equal(p.playing(),true);
    await p.poll({});assert.equal(p.playing(),true);assert.equal(p.video.style.visibility,'hidden');
    p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
    assert.equal(p.video.muted,false);assert.equal(p.video.style.visibility,'');
    await p.poll({});assert.equal(p.plays.length,1);assert.equal(p.playing(),false);
    assert.deepEqual(p.calls.filter(m=>m.type==='connect').map(m=>m.url),[URL_A]);
    const dialog=p.w.document.createElement('dialog');dialog.open=true;dialog.getClientRects=()=>[{}];p.player.append(dialog);
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',URL_B+'&list=PL1&index=3');
    p.setHook(m=>{      // the player plays the next video once the page's follow reaches it
      if(m.type==='connect')
        Object.assign(p.host,{video:'Ab3_dE5-gH7',ended:false,end:'',position:0,paused:false,playId:'b'.repeat(32)});
      return {...p.host};
    });
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
    dialog.remove();p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    p.video.currentTime=0;p.video.dispatchEvent(new p.w.Event('timeupdate'));
    await p.video.play();await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='connect').map(m=>[m.url,m.position]),[[URL_A,42],[URL_B+'&list=PL1&index=3',0]]);
  });
});

test('an end short of the video (a broken stream) is not followed, and the page says why',async t=>{
  const p=await endSession(t);
  Object.assign(p.host,{end:'early',endNote:'Playback stopped before the end of the video.',position:36,paused:true});
  p.deliver({type:'playback',playId:'a'.repeat(32),video:'aqz-KE-bpKQ',end:'early',
    endNote:'Playback stopped before the end of the video.',position:36});
  await settle();await p.tick();await settle();
  assert.deepEqual(p.plays,[]);
  assert.match(p.el('note').textContent,/stopped before the end/);
});

async function followToAnAd(t) {
  const p=await endSession(t,'detached');
  await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_B);
  p.player.classList.add('ad-showing');
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
  p.video.currentTime=0;await p.video.play();await settle();
  return p;
}
function adEndsAndContentStarts(p) {
  p.player.classList.remove('ad-showing');
  p.video.currentTime=.2;
  for(const type of ['playing','timeupdate','timeupdate']) p.video.dispatchEvent(new p.w.Event(type));
}

test('Start over in the player during the next video’s ad keeps the player on the video it restarted',async t=>{
  const p=await followToAnAd(t);
  assert.equal(p.playing(),true);   // YouTube's ad plays on the page
  Object.assign(p.host,{ended:false,end:'',position:0,paused:false});
  p.deliver({type:'playback',playId:'a'.repeat(32),video:'aqz-KE-bpKQ',end:'',endNote:'',position:0});
  await settle();
  adEndsAndContentStarts(p);await settle();await p.tick();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='connect').map(m=>m.url),[URL_A]);
});

test('a takeover pauses the loading ad once and leaves later plays to YouTube',async t=>{
  const p=await followToAnAd(t);
  let src='loading-ad';
  Object.defineProperty(p.video,'currentSrc',{get:()=>src});
  p.deliver({type:'released'});await settle();
  assert.equal(p.playing(),false);
  p.w.document.querySelector('#like').dispatchEvent(new p.w.KeyboardEvent('keydown',{key:' ',bubbles:true}));
  src='replacement-source';await p.video.play();
  assert.equal(p.playing(),false);
  await p.video.play(); // YouTube's Media Session handler can start it without a DOM click or key.
  await p.tick();
  assert.equal(p.playing(),true);
});

test('the page can start its ad immediately after takeover',async t=>{
  for(const ready of [0,4]) await t.test(ready?'playing ad':'before the first frame',async t=>{
    const p=await followToAnAd(t);
    Object.defineProperty(p.video,'readyState',{value:ready});
    let src='ad';Object.defineProperty(p.video,'currentSrc',{get:()=>src});
    p.deliver({type:'released'});await settle();
    assert.equal(p.playing(),false);
    if(ready) src='next-ad';
    await p.video.play();assert.equal(p.playing(),true);
    src='next-source';await p.video.play();assert.equal(p.playing(),true);
  });
});

test('switching off during a selection leaves the selected occurrence at its own position',async t=>{
  const p=await endSession(t);
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_A+'&list=PL1&index=2');
  p.video.currentTime=.2;p.el('back').click();await settle();
  assert.equal(p.video.currentTime,.2);
});

test('skipping the loading ad after release leaves its replacement playing',async t=>{
  const p=await followToAnAd(t);
  let src='ad';Object.defineProperty(p.video,'currentSrc',{get:()=>src});
  p.deliver({type:'released'});await settle();
  p.player.classList.remove('ad-showing');src='content';
  await p.video.play();assert.equal(p.playing(),true);
});

test('the restarted playback can finish again while its successor waits',async t=>{
  for(const resumed of ['ad','content']) await t.test(resumed,async t=>{
    const p=await followToAnAd(t);
    let src='ad';Object.defineProperty(p.video,'currentSrc',{get:()=>src});
    const playback=end=>p.deliver({type:'playback',playId:p.host.playId,video:p.host.video,end,position:end?104:0});
    p.player.querySelector('.ytp-mute-button button').click();await settle();
    playback('');await settle();
    assert.equal(p.playing(),false);
    if(resumed==='content') {
      p.player.classList.remove('ad-showing');src='content';await p.video.play();
      assert.equal(p.playing(),false);
    }
    await p.tick();await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
    playback('finished');await settle();
    assert.equal(p.playing(),true);
    if(resumed==='ad') assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
    adEndsAndContentStarts(p);await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.deepEqual(opens.map(m=>m.url),[URL_A,URL_B]);
    assert.deepEqual([opens[1].position,opens[1].muted],[.2,true]);
  });
});

test('selecting another playlist occurrence owns its handoff and ignores the earlier end',async t=>{
  for(const paired of [true,false]) await t.test(paired?'link':'index rewritten',async t=>{
    const first=URL_A+'&list=PL1&index=1', selected=URL_A+'&list=PL1&index=2';
    const p=await endSession(t,'attached',first), start=p.host.playId;
    if(paired) p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',selected);
    p.deliver({type:'playback',playId:start,video:p.host.video,end:'finished',position:104});
    assert.equal(p.plays.length,0);
    p.video.currentTime=.25;p.video.dispatchEvent(new p.w.Event('timeupdate'));
    p.host.playId='b'.repeat(32);
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();await p.tick();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.deepEqual(opens.map(m=>[m.url,m.position]),[[first,42],[selected,.25]]);
    p.deliver({type:'playback',playId:start,video:p.host.video,end:'finished',position:104});
    assert.equal(p.plays.length,0);
  });
});

test('restoring the tail leaves replacement media playing',async t=>{
  const p=await endSession(t);
  let src='first';
  Object.defineProperty(p.video,'currentSrc',{get:()=>src});
  await p.poll({ended:true});
  assert.equal(p.playing(),true);
  p.w.history.pushState({},'',URL_B);
  src='second';
  p.player.append(p.w.document.createElement('span'));
  await settle();
  assert.deepEqual([p.playing(),p.video.muted,p.video.style.visibility],[true,false,'']);
});

test('an ad already held never starts another paused ad',async t=>{
  const p=await endSession(t);
  let src='first-ad';
  Object.defineProperty(p.video,'currentSrc',{get:()=>src});
  p.player.classList.add('ad-showing');
  await p.video.play();await settle();
  assert.equal(p.playing(),false);
  src='other-ad';
  await p.poll({ended:true});
  assert.equal(p.playing(),false);
  assert.equal(p.plays.length,1);
});

test('returning to a new paused destination does not restart it',async t=>{
  const p=await endSession(t);
  await p.poll({ended:true});
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_B);
  p.el('back').click();await settle();
  assert.equal(p.playing(),false);
  assert.equal(p.plays.length,1);
});

test('the following video gets the mute setting the viewer chose during its ad',async t=>{
  const p=await followToAnAd(t);
  p.w.document.querySelector('.ytp-mute-button button').click();await settle();
  assert.equal(p.video.muted,true);
  adEndsAndContentStarts(p);await settle();
  const open=p.calls.filter(m=>m.type==='connect').at(-1);
  assert.deepEqual([open.url,open.muted],[URL_B,true]);
});

test('an automatic follow carries the caption size YouTube keeps then, as a handoff does',async t=>{
  const p=await followToAnAd(t);
  p.w.localStorage.setItem('yt-player-caption-display-settings',captionKept({fontSizeIncrement:2},1796766500000));
  adEndsAndContentStarts(p);await settle();
  const open=p.calls.filter(m=>m.type==='connect').at(-1);
  assert.deepEqual([open.url,{...open.caption}],[URL_B,{size:2,written:1796766500000}]);
});

test('the site mute at the end screen survives Replay and switching off',async t=>{
  for(const action of ['replay','disconnect']) await t.test(action,async t=>{
    const p=await endSession(t);
    const button=p.player.querySelector('.ytp-mute-button button');
    await p.poll({muted:false});
    button.setAttribute('aria-label','Mute');await settle();
    await p.poll({ended:true});
    button.setAttribute('aria-label','Mute');await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='mute'),[]);
    p.player.classList.add('ended-mode');await settle();
    button.setAttribute('aria-label','Unmute');await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='mute').map(m=>m.value),[true]);
    if(action==='disconnect') p.el('back').click();
    else p.deliver({type:'playback',playId:p.host.playId,video:p.host.video,end:'',position:0});
    await settle();assert.equal(p.video.muted,true);assert.equal(p.video.style.visibility,'');
  });
});

test('unmuting restores the site slider without changing the desktop volume',async t=>{
  const p=await endSession(t);
  const mute=p.player.querySelector('.ytp-mute-button button');
  for(const [muted,level] of [[true,0],[false,100]]) {
    p.video.muted=muted;mute.setAttribute('aria-label',muted?'Unmute':'Mute');
    p.slider.setAttribute('aria-valuenow',String(level));await settle();
  }
  assert.deepEqual(p.calls.filter(m=>m.type==='volume'),[]);
  p.slider.setAttribute('aria-valuenow','60');await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='volume').map(m=>m.value),[84]);
});

test('a pause before the end screen returns the silent video to the page',async t=>{
  const p=await endSession(t);
  await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('pause'));
  assert.deepEqual([p.video.muted,p.video.style.visibility],[false,'']);
  assert.match(p.el('note').textContent,/Open the YouTube tab/);
});

test('a follow waits for YouTube to commit the reported playlist entry',async t=>{
  const p=await endSession(t);
  await p.poll({ended:true});
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_A+'&list=PL1&index=2');
  p.video.currentTime=.24;await p.video.play();p.video.dispatchEvent(new p.w.Event('timeupdate'));
  assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
  p.video.dispatchEvent(new p.w.Event('timeupdate'));await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='connect').map(m=>m.position),[42,.24]);
});

test('each playlist visit can hand off the same video again at its own time',async t=>{
  const p=await endSession(t);
  for(const index of [1,2,2]) {
    await p.poll({ended:true});
    p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    const url=URL_A+'&list=PL1&index='+index;
    p.w.history.pushState({},'',url);
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    const before=p.calls.filter(m=>m.type==='connect').length;
    p.video.currentTime=.23;await p.video.play();await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect').length,before);
    p.host.end='';p.host.ended=false;
    p.video.dispatchEvent(new p.w.Event('timeupdate'));await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.equal(opens.length,before+1);
    assert.deepEqual([opens.at(-1).url,opens.at(-1).position,opens.at(-1).pageStart],[url,.23,false]);
  }
});

test('the page waits for a loaded matching video with its own end',async t=>{
  const p=await endSession(t);
  await p.poll({loading:true,ended:true});
  await p.poll({loading:false,seeking:true});
  p.player.classList.add('ad-showing');await p.video.play(); // the explicit handoff holds this ad
  await p.poll({seeking:false});
  assert.equal(p.video.currentTime,42);assert.equal(p.video.muted,false);
  assert.match(p.el('note').textContent,/ad in the browser/);
  p.player.classList.remove('ad-showing');
  Object.defineProperty(p.video,'duration',{value:Infinity,configurable:true});
  await p.poll({});assert.deepEqual(p.plays,[[42,false],[42,false]],'the held ad resumed at its own time');
  p.plays.length=0;
  Object.defineProperty(p.video,'duration',{value:65,configurable:true});
  await p.poll({});assert.equal(p.plays.length,1);assert.ok(p.video.currentTime<65);
  p.player.classList.add('ad-interrupting');await p.tick();
  assert.equal(p.playing(),true);assert.equal(p.video.muted,false);
  assert.equal(p.video.currentTime,p.plays[0][0]);
});

test('each status tells the player what YouTube does after the video the player finished, once YouTube settled it',async t=>{
  // YouTube's own orders (its page, signed out): Autoplay's countdown comes with its end screen; a playlist shows its
  // end screen alone and moves to its next video some 15 ms later (here a status lands between); with nothing next the
  // end screen stays. A status meanwhile says null (not known yet); a stop stays the end's answer until YouTube commits
  // to another video. Each step is read from the last status after it (a commit or a stop also goes at once).
  const classes=(...names)=>p=>p.player.classList.add(...names);
  const navigate=url=>p=>{p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));p.w.history.pushState({},'',url);
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));};
  const prompt=p=>{const dialog=p.w.document.createElement('div');dialog.setAttribute('aria-modal','true');
    dialog.getClientRects=()=>[{}];p.player.append(dialog);};
  const wait=()=>{};
  for(const [name,steps,told] of [
    ['Autoplay\'s countdown',[classes('ended-mode','countdown-running')],[true]],
    ['a playlist\'s next video',[classes('ended-mode'),navigate(URL_B+'&list=PL1&index=2')],[null,true]],
    ['nothing next, said with each status',[classes('ended-mode'),wait,wait],[null,false,false]],
    ['the countdown cancelled',[classes('ended-mode','countdown-running'),p=>p.player.classList.remove('countdown-running'),
      wait],[true,false,false]],
    ['YouTube\'s home page during the countdown',[classes('ended-mode','countdown-running'),
      navigate('https://www.youtube.com/')],[true,false]],
    ['a prompt waiting for the viewer',[prompt],[false]],
    ['YouTube\'s end held back (its tab out of view)',[p=>{p.video.pause();p.video.dispatchEvent(new p.w.Event('pause'));}],
      [false]],
    ['YouTube\'s error',[p=>{const error=p.w.document.createElement('div');error.className='ytp-error-content-wrap';
      error.getClientRects=()=>[{}];p.player.append(error);}],[false]],
    ['an ad replacing the countdown, then the countdown again',[classes('ended-mode','countdown-running'),
      p=>{p.player.classList.remove('countdown-running');p.player.classList.add('ad-showing');},wait,
      p=>{p.player.classList.remove('ad-showing');p.player.classList.add('countdown-running');}],[true,null,null,true]],
    ['its end screen, an ad, its end screen again',[classes('ended-mode'),classes('ad-showing'),
      p=>p.player.classList.remove('ad-showing'),wait],[null,null,null,false]],
    ['a prompt, then dismissed with nothing next',[classes('ended-mode'),prompt,
      p=>p.player.querySelector('[aria-modal]').remove(),wait],[null,false,false,false]],
    ['an ad after the stop',[classes('ended-mode'),wait,classes('ad-showing')],[null,false,false]],
    ['the countdown after the stop',[classes('ended-mode'),wait,classes('countdown-running')],[null,false,true]],
  ]) await t.test(name,async t=>{
    const p=await endSession(t);
    await p.poll({ended:true});
    const said=[];
    for(const step of steps) {
      step(p);await p.poll({});
      said.push(p.calls.filter(m=>m.type==='status' && 'upNext' in m).at(-1).upNext);
    }
    assert.deepEqual(said,told);
  });
});

test('a commit or a stop at the end goes to the player at once, not with the next timed status',async t=>{
  const statuses=p=>p.calls.filter(m=>m.type==='status' && 'upNext' in m).map(m=>m.upNext);
  const navigate=(p,url)=>{p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',url);p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));};
  await t.test('the countdown, then cancelled',async t=>{
    const p=await endSession(t);
    await p.poll({ended:true});
    p.player.classList.add('ended-mode','countdown-running');await settle();
    assert.deepEqual(statuses(p),[true]);
    p.player.classList.remove('countdown-running');await settle();
    assert.deepEqual(statuses(p),[true,false]);
  });
  await t.test('a bare end screen waits for a second look, a prompt does not',async t=>{
    const p=await endSession(t);
    await p.poll({ended:true});
    p.player.classList.add('ended-mode');await settle();
    assert.deepEqual(statuses(p),[]);
    await p.poll({});
    p.player.append(p.w.document.createElement('div'));await settle();     // the page changes before the next status
    assert.deepEqual(statuses(p),[null]);
    const dialog=p.w.document.createElement('div');dialog.setAttribute('aria-modal','true');
    dialog.getClientRects=()=>[{}];p.player.append(dialog);p.video.dispatchEvent(new p.w.Event('pause'));await settle();
    assert.deepEqual(statuses(p),[null,false]);
  });
  await t.test('YouTube\'s home page during the countdown',async t=>{
    const p=await endSession(t);
    await p.poll({ended:true});
    p.player.classList.add('ended-mode','countdown-running');await settle();
    navigate(p,'https://www.youtube.com/');await settle();
    assert.deepEqual(statuses(p),[true,false]);
  });
  await t.test('another video after the stop',async t=>{
    const p=await endSession(t);
    await p.poll({ended:true});
    p.player.classList.add('ended-mode');await p.poll({});await p.poll({});
    navigate(p,URL_B+'&list=PL1&index=3');await settle();
    assert.deepEqual(statuses(p),[null,false,true]);
  });
});

test('replay withdraws the page countdown and lets the same video finish again',async t=>{
  const p=await endSession(t);
  const frames=()=>p.calls.filter(m=>m.type==='overlay');
  Object.defineProperty(p.w.document,'visibilityState',{value:'visible'});
  p.player.getBoundingClientRect=()=>({left:0,top:0,width:500,height:300});
  p.video.muted=true;
  await p.poll({ended:true});await p.tick();
  assert.equal(frames().at(-1).value.visible,true);
  const cancel=p.w.document.createElement('button');cancel.className='ytp-autonav-endscreen-upnext-cancel-button';
  let cancelled=0;cancel.onclick=()=>{cancelled++;p.player.classList.remove('countdown-running');};p.player.append(cancel);
  p.player.classList.add('ended-mode','countdown-running');await p.poll({});
  assert.equal(frames().at(-1).value.visible,false);
  assert.equal(p.playing(),true,'the countdown can appear before the last sample plays');
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));assert.equal(p.video.muted,true);
  p.video.currentTime=0;await p.video.play();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='pause'),[],'a site play is a trusted media event');
  p.video.currentTime=99;p.player.querySelector('.ytp-play-button').click();
  assert.equal(p.video.currentTime,0,'Replay withdraws the countdown before the player replies');
  assert.deepEqual(p.calls.filter(m=>m.type==='pause').map(m=>m.value),[false]);
  assert.equal(p.playing(),false);
  await p.poll({ended:false,paused:false,position:3});
  assert.equal(cancelled,0);
  // YouTube took its end screen and countdown down when the video played again.
  p.player.classList.remove('ended-mode','countdown-running');await p.poll({ended:true,paused:true});
  assert.equal(p.plays.length,3);assert.equal(frames().at(-1).value.visible,true);
});

test('a modal stop waits for the viewer before repeating the media YouTube set to loop',async t=>{
  const p=await endSession(t);
  p.video.loop=true;
  const dialog=p.w.document.createElement('div');dialog.setAttribute('aria-modal','true');
  dialog.getClientRects=()=>[{}];p.player.append(dialog);
  await p.poll({ended:true});
  assert.deepEqual(p.calls.filter(m=>m.type==='pause'),[]);assert.deepEqual(p.plays,[]);
  dialog.remove();await p.poll({});await p.poll({});
  assert.deepEqual(p.calls.filter(m=>m.type==='pause').map(m=>m.value),[false]);
  assert.deepEqual(p.plays,[]);assert.equal(p.video.muted,false);
});

test('a temporary page mute preserves the desktop volume and the next slider change still reaches it',async t=>{
  const p=await endSession(t);p.video.volume=.5;
  await p.poll({ended:true});
  p.video.dispatchEvent(new p.w.Event('volumechange'));await settle();
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
  p.video.dispatchEvent(new p.w.Event('volumechange'));await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='volume'),[]);
  p.video.volume=.125;p.video.dispatchEvent(new p.w.Event('volumechange'));await settle();
  p.slider.setAttribute('aria-valuenow','100');await settle(); // YouTube refreshed its unchanged slider
  assert.deepEqual(p.calls.filter(m=>m.type==='volume'),[]);
  p.slider.setAttribute('aria-valuenow','12.5');await settle();
  p.slider.setAttribute('aria-valuenow','50');await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='volume').map(m=>m.value),[50,79]);
});

test('losing the tab or a refused finish restores the page mute',async t=>{
  const p=await endSession(t);let refuse;
  p.video.play=()=>new Promise((_ok,no)=>{refuse=no;});
  await p.poll({ended:true});
  assert.equal(p.video.muted,true);refuse(Error('blocked'));await settle();
  assert.equal(p.video.muted,false);assert.equal(p.playing(),false);
  assert.match(p.el('note').textContent,/Open the YouTube tab/);
  await p.poll({ended:false});await p.poll({ended:true});
  p.deliver({type:'released'});
  assert.equal(p.video.muted,false);assert.equal(p.video.style.visibility,'');
  refuse(Error('released'));await settle();
  assert.equal(p.video.muted,false);assert.equal(p.el('note').textContent,'Playback moved to another tab.');
});

test('a pushed end reaches a hidden page without its timer and a pushed replay leaves the end',async t=>{
  const p=await endSession(t,'detached'),event={type:'playback',video:p.host.video,playId:p.host.playId};
  p.deliver({...event,playId:'old',end:'finished',position:100});assert.deepEqual(p.plays,[]);
  p.deliver({...event,end:'finished',position:104});
  assert.equal(p.video.muted,true);assert.equal(p.plays.length,1);
  p.deliver({...event,end:'',position:2});
  assert.equal(p.video.currentTime,2);assert.equal(p.video.muted,false);assert.equal(p.playing(),false);
});

test('turning off once the page finished leaves its own countdown and position alone',async t=>{
  const p=await endSession(t);await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
  const time=p.video.currentTime;p.player.classList.add('ended-mode','countdown-running');
  const cancel=p.w.document.createElement('button');cancel.className='ytp-autonav-endscreen-upnext-cancel-button';
  cancel.onclick=()=>assert.fail('an extension click on Cancel');p.player.append(cancel);
  p.el('back').click();await settle();
  assert.equal(p.video.currentTime,time);assert.equal(p.playing(),false);assert.equal(p.plays.length,1);
});

test('YouTube owns a following pre-roll and post-roll until the main video starts',async t=>{
  const p=await endSession(t,'detached');await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
  p.player.classList.add('ad-showing');await p.video.play();await settle();
  assert.equal(p.playing(),true);assert.equal(p.video.muted,false);
  assert.equal(p.player.classList.contains('luxacris-native-active'),false);
  assert.ok(p.calls.some(m=>m.type==='followNote' && m.value==='ad' && m.playId===p.host.playId));
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));p.w.history.pushState({},'',URL_B);
  p.video.pause();p.player.classList.remove('ad-showing');
  p.video.currentTime=0;p.video.dispatchEvent(new p.w.Event('timeupdate'));
  p.player.classList.add('ad-showing');p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
  await p.video.play();p.video.currentTime=13;p.video.dispatchEvent(new p.w.Event('timeupdate'));await p.tick();
  assert.equal(p.playing(),true);assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
  p.player.classList.remove('ad-showing');await p.video.play();await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').length,1,'the reused element still has the ad clock');
  p.video.currentTime=.375;p.video.dispatchEvent(new p.w.Event('timeupdate'));await settle();
  const next=p.calls.filter(m=>m.type==='connect');assert.equal(next.length,2);
  assert.deepEqual([next[1].url,next[1].position,next[1].pageStart,next[1].follow],[URL_B,.375,false,p.host.playId]);
  assert.equal(p.playing(),false);
});

test('dismissing a stop on the new page leaves its paused video alone',async t=>{
  const p=await endSession(t);await p.poll({ended:true});
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));p.w.history.pushState({},'',URL_B);
  const dialog=p.w.document.createElement('dialog');dialog.open=true;dialog.getClientRects=()=>[{}];p.player.append(dialog);
  await p.video.play();p.video.pause();
  p.video.currentTime=1;p.video.dispatchEvent(new p.w.Event('timeupdate'));
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));dialog.remove();await p.tick();await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
  await p.video.play();await settle();assert.equal(p.calls.filter(m=>m.type==='connect').length,2);
});

test('the next main video supersedes an outstanding status when it starts',async t=>{
  const p=await endSession(t);await p.poll({ended:true});let respond;
  p.setHook(m=>m.type==='status'?new Promise(r=>{respond=r}):{...p.host});
  const waiting=p.poll({});await settle();assert.equal(typeof respond,'function');
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));p.w.history.pushState({},'',URL_B);
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
  p.video.currentTime=.5;await p.video.play();p.video.dispatchEvent(new p.w.Event('timeupdate'));await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').length,2);assert.equal(p.playing(),false);
  respond({...p.host});await waiting;
});

test('an interrupted silent finish restores the element and waits for another opportunity',async t=>{
  for(const stop of ['unmute','rewind','new source','navigation','pagehide','other ended','ad']) await t.test(stop,async t=>{
    const p=await endSession(t);let src='recording';
    Object.defineProperty(p.video,'currentSrc',{get:()=>src});await p.poll({ended:true});
    const ev=name=>p.video.dispatchEvent(new p.w.Event(name));
    if(stop==='other ended') {
      const other=p.w.document.createElement('video');p.player.append(other);
      other.dispatchEvent(new p.w.Event('ended'));assert.equal(p.video.muted,true);return;
    }
    if(stop==='new source') {src='replacement';Object.defineProperty(p.video,'duration',{value:NaN});ev('loadedmetadata');}
    if(stop==='unmute') {p.video.muted=false;ev('volumechange');assert.equal(p.playing(),false);}
    if(stop==='rewind') {p.video.currentTime=20;ev('seeked');assert.equal(p.playing(),false);}
    if(stop==='navigation') p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    if(stop==='pagehide') p.w.dispatchEvent(new p.w.Event('pagehide'));
    if(stop==='ad') {p.player.classList.add('ad-showing');await settle();}
    assert.equal(p.video.muted,false);assert.equal(p.video.style.visibility,'');
    if(['navigation','pagehide'].includes(stop)) assert.equal(p.playing(),false);
    if(stop==='ad') {
      p.player.classList.remove('ad-showing');ev('loadedmetadata');await settle();
      assert.equal(p.video.muted,true);assert.equal(p.playing(),true);
    }
  });
});

test('the attached picture uncovers a post-roll and its controls',async t=>{
  const p=await endSession(t);
  Object.defineProperty(p.w.document,'visibilityState',{value:'visible'});
  p.player.getBoundingClientRect=()=>({left:0,top:0,width:500,height:300});
  await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));await p.tick();
  const frame=()=>p.calls.filter(m=>m.type==='overlay').at(-1).value.visible;
  assert.equal(frame(),true);
  p.player.classList.add('ad-showing');await p.video.play();await p.tick();await settle();
  assert.equal(frame(),false);assert.equal(p.playing(),true);assert.equal(p.video.muted,false);
  assert.equal(p.player.classList.contains('luxacris-attached'),false);
});

test('a visible YouTube error replaces the waiting message without finishing the video',async t=>{
  const p=await endSession(t,'detached');let reject;
  p.video.play=()=>new Promise((_resolve,no)=>{reject=no;});await p.poll({ended:true});
  reject(Error('blocked'));await settle();
  const error=p.w.document.createElement('div');error.className='ytp-error-content-wrap';error.getClientRects=()=>[{}];
  p.player.append(error);await settle();
  assert.equal(p.el('note').textContent,'YouTube cannot play the video in the browser.');
  assert.equal(p.calls.filter(m=>m.type==='followNote').at(-1).value,'unavailable');
  assert.equal(p.video.muted,false);
});

test('a page with no usable video waits for its own media and explains the stop',async t=>{
  for(const kind of ['error','zero']) await t.test(kind,async t=>{
    const p=await endSession(t);
    const field=kind==='error'?'error':'duration';
    Object.defineProperty(p.video,field,{configurable:true,value:kind==='error'?{code:4}:0});await p.poll({ended:true});
    assert.deepEqual(p.plays,[]);assert.equal(p.el('note').textContent,'YouTube cannot play the video in the browser.');
    Object.defineProperty(p.video,field,{value:kind==='error'?null:100});
    p.video.dispatchEvent(new p.w.Event('loadedmetadata'));await settle();
    assert.equal(p.plays.length,1);assert.equal(p.el('note').textContent,'');
  });
});

test('a refused finish retries when the tab becomes visible and clears the waiting message',async t=>{
  const p=await endSession(t);const play=p.video.play;p.video.play=async()=>{throw Error('blocked');};
  await p.poll({ended:true});assert.match(p.el('note').textContent,/Open the YouTube tab/);
  const dialog=p.w.document.createElement('div');dialog.setAttribute('aria-modal','true');dialog.hidden=true;p.player.append(dialog);
  p.video.play=play;Object.defineProperty(p.w.document,'hidden',{value:false});
  p.w.document.dispatchEvent(new p.w.Event('visibilitychange'));await settle();
  assert.equal(p.playing(),true);assert.equal(p.video.muted,true);assert.equal(p.el('note').textContent,'');
});

test('the player volume plays the page level: a page volume multiplies, mpv cubes its own',()=>{
  const p=page();
  try {
    const playerVolume=p.w.LuxAcris.playerVolume;
    for(const [page,player] of [[1,100],[.5,79],[.125,50],[.37,72],[0,0],[2,100],[-1,0],[NaN,0],[undefined,0]])
      assert.equal(playerVolume(page),player,String(page));
    for(let v=0;v<=1;v+=.01) assert.ok(Math.abs((playerVolume(v)/100)**3-v)<=.02,'within a step of the page level');
  } finally {p.dom.window.close();}
});

test('YouTube\'s slider shows a player volume as the least whole level at or above it, never 0',()=>{
  const p=page();
  try {
    const {pageLevel,playerVolume}=p.w.LuxAcris;
    for(let volume=0;volume<=100;volume++) {
      const level=pageLevel(volume);
      assert.ok(Number.isInteger(level) && level>=1 && level<=100,String(volume));
      assert.ok(playerVolume(level/100)>=volume,`${volume}: at or above`);
      assert.ok(level===1 || (level-1)/100<(volume/100)**3,`${volume}: the least`);
    }
    assert.deepEqual([15,60,72,100,150].map(pageLevel),[1,22,38,100,100]);
  } finally {p.dom.window.close();}
});

test('the switch carries the main player volume and mute; a video that follows carries neither',async()=>{
  const p=page();await settle();
  try {
    // A hover preview before the main player, muted with its own volume: never the one read.
    const preview=p.w.document.createElement('video');preview.className='html5-main-video';
    preview.volume=.1;preview.muted=true;p.w.document.body.prepend(preview);
    p.slider.setAttribute('aria-valuenow','37');p.video.volume=.37;p.video.muted=false;
    p.el('connect').click();await settle();
    const first=p.calls.find(m=>m.type==='connect');
    assert.equal(first.volume,72);assert.equal(first.muted,false);
    p.el('back').click();await settle();
    p.w.document.querySelector('.ytp-mute-button button').click();     // YouTube's own mute button
    p.el('connect').click();await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).muted,true);
    assert.equal(p.video.muted,true,'the page keeps its own mute');
    p.w.history.pushState({},'',URL_B);
    p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,speed:1,paused:false});
    await p.tick();await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.equal(opens.length,3,'the next video follows');
    const follow=opens[2];
    assert.equal(follow.url,URL_B);
    assert.equal('volume' in follow,false);assert.equal('muted' in follow,false);
  } finally {p.dom.window.close();}
});

// YouTube's player as page-audio.js sets its sound, as measured on YouTube's page: it holds whole levels (the whole
// level below one asked), its slider shows the level held and 0 while muted, its mute button the mute, and unMute
// raises a level below 5 to 5.
function youtubeSound(p,level,muted) {
  const site=p.w.document.getElementById('movie_player'), button=p.w.document.querySelector('.ytp-mute-button button'),
    log=[];
  let held=level;
  const show=()=>{
    button.setAttribute('aria-label',p.video.muted ? 'Unmute (m)' : 'Mute (m)');
    p.slider.setAttribute('aria-valuenow',String(p.video.muted ? 0 : held));
  };
  p.video.muted=muted;show();
  // the viewer's drag of YouTube's slider, their press of its mute button
  site.drag=level=>{held=level;show();};
  site.press=()=>{button.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));p.video.muted=!p.video.muted;show();};
  // the viewer's click on YouTube's slider: YouTube takes the level, unmuted
  site.click=level=>{p.slider.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));p.video.muted=false;held=level;show();};
  Object.assign(site,{getVolume:()=>held,isMuted:()=>p.video.muted,
    setVolume:l=>{log.push(['setVolume',l,!p.video.paused]);held=Math.floor(l);show();},
    mute:()=>{log.push(['mute',!p.video.paused]);p.video.muted=true;show();},
    unMute:()=>{log.push(['unMute',!p.video.paused]);p.video.muted=false;held=Math.max(held,5);show();}});
  return log;
}
const youtubeNow=p=>{const site=p.w.document.getElementById('movie_player');return [site.getVolume(),site.isMuted()];};
async function chooseLocation(p,name,reply) {
  p.setResponse(reply);
  p.w.document.querySelector('.ytp-settings-button').click();
  const choose=text=>[...p.w.document.querySelectorAll('.luxacris-menu button')].find(b=>b.textContent.includes(text)).click();
  choose('Playback location');choose(name);await settle();
  return p.calls.filter(m=>m.type==='mode').at(-1);
}
const sounds=p=>p.calls.filter(m=>['volume','mute'].includes(m.type)).map(m=>[m.type,m.value]);

test('the switch to In the page shows the player\'s sound on YouTube\'s controls and puts YouTube\'s own back after',
  async()=>{
  // Two owners: what plays in the page is the player's (the viewer's latest, set in its window or on YouTube's
  // controls, at most 100 %), and the switch changes none of it; YouTube's controls show it as the whole level YouTube
  // holds at or above it, never 0, and that write is no move of the viewer's; YouTube's own sound comes back when its
  // own player takes over. Not at a refused switch, nor at the Detached window.
  const p=page(URL_A,{});await settle();
  try {
    const log=youtubeSound(p,50,false), before=youtubeNow(p);
    p.setResponse({ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:79,muted:false});
    p.el('connect').click();await settle();
    const refused=await chooseLocation(p,'In the page',{ok:false,error:'Attached playback currently requires Windows.'});
    assert.equal(refused.value,'attached');assert.equal(log.length,0,'a refused switch writes nothing');
    const attach=await chooseLocation(p,'In the page',{ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',
      paused:true,volume:15,muted:true});                // set in the window meanwhile
    assert.equal('volume' in attach,false);assert.equal('muted' in attach,false);
    assert.deepEqual(log.map(entry=>entry.slice(0,entry[0]==='setVolume' ? 2 : 1)),[['mute'],['setVolume',1]]);
    assert.deepEqual(youtubeNow(p),[1,true]);
    assert.deepEqual(sounds(p),[],'its own write is no move of the viewer\'s');
    log.length=0;
    await chooseLocation(p,'Detached window',{ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',paused:true,
      volume:15,muted:true});
    assert.equal(log.length,0);
    await chooseLocation(p,'In the page',{ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,
      volume:15,muted:false});                           // unmuted in the window since: YouTube's slider at 1
    assert.deepEqual(youtubeNow(p),[1,false]);
    assert.deepEqual(sounds(p),[],'its own write is no move of the viewer\'s: the player stays at 15 %');
    p.el('back').click();await settle();                 // the switch off: YouTube's own player again
    assert.deepEqual(youtubeNow(p),before);assert.deepEqual(sounds(p),[]);
  } finally {p.dom.window.close();}
});

test('a move on YouTube\'s controls in the page is the viewer\'s: the player takes it, YouTube keeps it after',async()=>{
  const p=page(URL_A,{});await settle();
  try {
    const log=youtubeSound(p,50,true);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:79,muted:false});
    p.el('connect').click();await settle();              // in the page at once: YouTube shows the player's sound
    assert.deepEqual(youtubeNow(p),[50,false]);assert.deepEqual(sounds(p),[]);
    p.w.document.getElementById('movie_player').drag(30);await settle();   // the viewer's move on YouTube's slider
    assert.deepEqual(sounds(p),[['volume',67]]);                       // the player's scale (LuxAcris.playerVolume)
    log.length=0;
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[30,true],'their level stays; the mute YouTube had comes back');
    assert.deepEqual(log.map(([name])=>name),['mute','setVolume'],'the whole of YouTube\'s own');
  } finally {p.dom.window.close();}
  const q=page(URL_A,{});await settle();
  try {
    youtubeSound(q,50,false);
    q.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:79,muted:false});
    q.el('connect').click();await settle();
    q.w.document.getElementById('movie_player').press();await settle();  // the viewer's press of YouTube's mute button
    assert.deepEqual(sounds(q),[['mute',true]]);
    q.el('back').click();await settle();
    assert.deepEqual(youtubeNow(q),[50,true],'their mute stays');
  } finally {q.dom.window.close();}
});

test('the viewer\'s moves on YouTube\'s controls in the page stay YouTube\'s through a trip to the detached window',
  async()=>{
  // One record of YouTube's own sound: read the first time the picture takes its controls, each move of the viewer's
  // there written into it exactly (97 and 98 apart, though both are the player's 99), put back whole.
  const reply={ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:79,muted:false};
  for(const [name,move,player,kept] of [
    ['a level',site=>site.drag(30),{volume:90},[30,false]],
    ['a mute',site=>site.press(),{muted:false},[50,true]]]) {
    const p=page();await settle();
    try {
      youtubeSound(p,50,false);
      p.setResponse(reply);p.el('connect').click();await settle();
      move(p.w.document.getElementById('movie_player'));await settle();
      await chooseLocation(p,'Detached window',{...reply,mode:'detached'});
      await chooseLocation(p,'In the page',{...reply,...player});      // changed in the player's window meanwhile
      p.el('back').click();await settle();
      assert.deepEqual(youtubeNow(p),kept,name);
    } finally {p.dom.window.close();}
  }
  const p=page();await settle();
  try {
    youtubeSound(p,50,false);
    p.setResponse({...reply,volume:99});p.el('connect').click();await settle();
    assert.deepEqual(youtubeNow(p),[98,false]);
    p.w.document.getElementById('movie_player').drag(97);await settle();
    assert.deepEqual(sounds(p),[],'the player\'s 99 either way');
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[97,false],'YouTube\'s exact level');
  } finally {p.dom.window.close();}
});

test('an unmute on YouTube\'s button in the page changes the player\'s mute alone',async()=>{
  const p=page();await settle();
  try {
    youtubeSound(p,50,false);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
    p.el('connect').click();await settle();
    assert.deepEqual(youtubeNow(p),[1,true]);
    p.w.document.getElementById('movie_player').unMute();await settle();     // YouTube raises its level to 5 with it
    assert.deepEqual(sounds(p),[['mute',false]]);
    assert.deepEqual(youtubeNow(p),[1,false],'the level YouTube moved put back');
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[50,false]);
  } finally {p.dom.window.close();}
});

test('the switch takes a muted YouTube\'s volume from its player, not its slider\'s 0',async()=>{
  const p=page();await settle();
  try {
    youtubeSound(p,50,true);
    assert.equal(p.slider.getAttribute('aria-valuenow'),'0');
    p.setResponse({ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:79,muted:true});
    p.el('connect').click();await settle();
    const {volume,muted}=p.calls.find(m=>m.type==='connect');
    assert.deepEqual({volume,muted},{volume:79,muted:true});
  } finally {p.dom.window.close();}
});

test('YouTube\'s own sound plays an ad before the next video, the page going away and the switch off',async t=>{
  await t.test('an ad',async t=>{
    const p=await endSession(t,'detached');
    youtubeSound(p,50,false);
    Object.assign(p.host,{mode:'attached',volume:15,muted:true});
    await chooseLocation(p,'In the page',{...p.host});
    assert.deepEqual(youtubeNow(p),[1,true]);
    await p.poll({ended:true});
    p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',URL_B);
    p.player.classList.add('ad-showing');
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
    p.video.currentTime=0;await p.video.play();await settle();
    assert.match(p.el('note').textContent,/ad/i);
    assert.deepEqual(youtubeNow(p),[50,false]);
  });
  await t.test('the page going away',async t=>{
    const p=page();t.after(()=>p.w.close());await settle();
    youtubeSound(p,50,false);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
    p.el('connect').click();await settle();
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide'));
    assert.deepEqual(youtubeNow(p),[50,false]);
  });
  await t.test('the switch off while the end-of-video tail plays: parked first',async t=>{
    const p=await endSession(t,'detached');
    const log=youtubeSound(p,50,false);
    Object.assign(p.host,{mode:'attached',volume:15,muted:true});
    await chooseLocation(p,'In the page',{...p.host});
    await p.poll({ended:true});
    assert.equal(p.playing(),true);
    log.length=0;
    p.el('back').click();await settle();
    assert.deepEqual(log,[['unMute',false],['setVolume',50,false]]);
    assert.deepEqual(youtubeNow(p),[50,false]);
  });
});

test('a reload of a tab playing in the page shows the player\'s sound on YouTube\'s controls again',async t=>{
  const p=page(URL_A,{navigation:'reload',sessionActive:true});
  t.after(()=>p.w.close());
  youtubeSound(p,50,false);
  p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
  await settle();await settle();
  assert.ok(p.calls.some(m=>m.type==='status'),'the session restored');
  assert.deepEqual(youtubeNow(p),[1,true]);
  p.el('back').click();await settle();
  assert.deepEqual(youtubeNow(p),[50,false]);
});

test('a click on YouTube\'s slider in the page takes the level clicked, with the unmute YouTube makes with it',
  async()=>{
  // Each change is the control the viewer used: a pointer or a key on the slider is a slider move (the level, and the
  // unmute YouTube makes with it); the mute button, a mute press (the mute alone).
  const p=page();await settle();
  try {
    youtubeSound(p,50,false);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
    p.el('connect').click();await settle();
    assert.deepEqual(youtubeNow(p),[1,true]);
    const site=p.w.document.getElementById('movie_player');
    site.click(59);await settle();                       // at 15 % muted, a click at 59 on YouTube's slider
    assert.deepEqual(sounds(p).sort(),[['mute',false],['volume',84]]);
    assert.deepEqual(youtubeNow(p),[59,false],'the level clicked stays');
    site.click(59);await settle();                       // the same level again: no change
    site.press();await settle();                         // then YouTube's mute button
    assert.deepEqual(sounds(p).slice(2),[['mute',true]]);
    p.slider.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'ArrowUp',bubbles:true}));
    site.unMute();site.drag(64);await settle();          // a key on the slider: YouTube unmutes and steps up
    assert.deepEqual(sounds(p).slice(3).sort(),[['mute',false],['volume',86]]);
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[64,false],'the viewer\'s YouTube choice');
  } finally {p.dom.window.close();}
});

// The page with YouTube's sound at `level` and `muted`, playing in the player (`reply`: its status). press: a key as the
// browser gives it (cancelable); applied: YouTube has applied a key (the page reads it in the task after the key's at
// the latest); sent: the volume, mute and speed requests, each with whether a key made it (byKey). arrows(takes): YouTube's
// own Up and Down where it takes them, the level 5 up or down within 0-100 and the key kept from the page (its default
// prevented) at an end too; where `takes()` is false it leaves the key to the page (a scroll), as outside its player.
async function soundKeys(t,level=50,muted=false,reply={}) {
  const p=page();t.after(()=>p.w.close());await settle();
  youtubeSound(p,level,muted);
  p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:false,
    volume:p.w.LuxAcris.playerVolume(level/100),muted,speed:1,...reply});
  p.el('connect').click();await settle();
  const site=p.w.document.getElementById('movie_player'), body=p.w.document.body;
  const press=(name,target=body,options={})=>
    target.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:name,bubbles:true,cancelable:true,...options}));
  const applied=()=>new Promise(resolve=>p.w.setTimeout(resolve,0));
  const sent=()=>p.calls.filter(m=>['volume','mute','speed'].includes(m.type)).map(m=>[m.type,m.value,m.byKey===true]);
  const arrows=(takes=()=>true)=>p.w.document.addEventListener('keydown',event=>{
    const step={ArrowUp:5,ArrowDown:-5}[event.key];
    if(!step || !takes()) return;
    event.preventDefault();site.drag(Math.min(100,Math.max(0,site.getVolume()+step)));
  });
  return {p,site,body,press,applied,sent,arrows};
}

test('a change YouTube\'s own keys make reaches the player as a key\'s, one made with the mouse does not',async t=>{
  // The player says a key's volume, mute or speed on the picture, as its own key's (BrowserBridge); the mouse on
  // YouTube's controls shows the change there, as on the player's own controls.
  const {p,site,body,sent}=await soundKeys(t);
  const key=(target,name)=>target.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:name,bubbles:true}));
  site.click(59);await settle();                       // the mouse on YouTube's slider, then its mute button
  site.press();await settle();
  key(body,'m');await settle();                         // M: YouTube's own unmute
  key(body,'ArrowDown');site.drag(40);await settle();   // Down: YouTube steps its level down
  site.press();await settle();                          // the mouse after a key: no key's
  key(body,'>');await settle();                         // the page's own step of YouTube's speeds
  p.w.document.querySelector('.ytp-settings-button').click();
  const choose=text=>[...p.w.document.querySelectorAll('.luxacris-menu button')].find(b=>b.textContent.includes(text)).click();
  choose('Playback speed');choose('1.5');await settle();    // a speed picked in the gear menu
  assert.deepEqual(sent(),[['volume',84,false],['mute',true,false],['mute',false,true],['volume',74,true],
    ['mute',true,false],['speed',1.25,true],['speed',1.5,false]]);
});

test('a YouTube key YouTube takes says what it ends at: at an end of the range, and where the player has it already',
  async t=>{
  // As the player's own Up at its top says the volume again; a key YouTube leaves to the page (a scroll) says nothing.
  const {press,applied,sent,arrows}=await soundKeys(t,100,false,{speed:4});
  let takes=true;arrows(()=>takes);
  press('ArrowUp');await applied();press('>');await settle();
  takes=false;press('ArrowDown');await applied();     // a key YouTube leaves to the page
  assert.deepEqual(sent(),[['volume',100,true],['speed',4,true]]);
  // In the detached window the player's volume and mute set in its window (79 %, muted) are where YouTube's 55 to 50
  // and its M lead.
  const low=await soundKeys(t,55,false,{mode:'detached',speed:.25});
  low.arrows();
  low.p.setResponse({ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',paused:false,volume:79,muted:true,speed:.25});
  await low.p.tick();await settle();
  low.press('ArrowDown');await low.applied();low.press('<');await settle();
  low.press('m');await low.applied();
  low.site.drag(0);await settle();                     // YouTube's own change, then Down at 0
  low.press('ArrowDown');await low.applied();
  assert.deepEqual(low.sent(),[['volume',79,true],['speed',.25,true],['mute',true,true],['volume',0,false],
    ['volume',0,true]]);
});

test('a YouTube key owns only the change YouTube makes with it',async t=>{
  // Not a change after a press YouTube left to the page, another key, Tab, typing in a field or Enter on YouTube's mute
  // button (a button's own key, as the player's buttons say nothing).
  const {p,site,body,press,applied,sent,arrows}=await soundKeys(t,100);
  const field=body.appendChild(p.w.document.createElement('input')), mute=p.w.document.querySelector('.ytp-mute-button button');
  let takes=true;arrows(()=>takes);
  press('ArrowUp');await applied();                    // YouTube takes Up at 100: said
  takes=false;press('ArrowUp');await applied();        // a press it leaves to the page ends with its task
  site.click(70);await settle();                       // then the mouse
  press('t');site.drag(90);await applied();
  press('Tab');await applied();site.drag(85);await settle();
  press('ArrowDown',field);site.drag(80);await applied();
  mute.focus();press('Enter',mute);site.mute();await applied();
  assert.deepEqual(sent(),[['volume',100,true],['volume',89,false],['volume',97,false],['volume',95,false],
    ['volume',93,false],['mute',true,false]]);
});

test('Up that unmutes steps the volume; M is a mute press and Up a key also on YouTube\'s focused slider',async t=>{
  const {p,site,press,applied,sent}=await soundKeys(t,50,true);
  press('ArrowUp');site.unMute();site.drag(55);await applied();   // YouTube unmutes and steps the level: both, Up's said
  assert.deepEqual([sent(),youtubeNow(p)],[[['mute',false,false],['volume',82,true]],[55,false]]);
  const low=await soundKeys(t,3,true);                 // 31 %, muted
  low.p.slider.setAttribute('role','slider');low.p.slider.tabIndex=0;low.p.slider.focus();
  low.press('m',low.p.slider);low.site.unMute();await low.applied();   // its unmute raises the level to 5: written back
  assert.deepEqual(youtubeNow(low.p),[3,false]);
  low.press('ArrowUp',low.p.slider);low.site.drag(8);await low.applied();
  assert.deepEqual([low.sent(),youtubeNow(low.p)],[[['mute',false,true],['volume',43,true]],[8,false]]);
});

test('a queued sound value goes with its own key\'s flag, and a held key\'s repeats are each the key\'s',async t=>{
  const {p,site,press,applied,sent}=await soundKeys(t);
  let release;
  p.setHook(m=>m.type==='volume' && !release ? new Promise(resolve=>{release=()=>resolve({ok:true,loaded:true,
    video:'aqz-KE-bpKQ',mode:'attached',volume:m.value});}) : {ok:true,loaded:true,video:'aqz-KE-bpKQ',mode:'attached'});
  press('ArrowDown');site.drag(45);await applied();
  press('ArrowDown',undefined,{repeat:true});site.drag(40);await applied();
  site.click(30);await settle();                       // the mouse, while the first is on its way
  release();await settle();
  press('ArrowDown');site.drag(25);await applied();
  press('ArrowDown',undefined,{repeat:true});site.drag(20);await applied();
  press('ArrowDown');p.w.setTimeout(()=>site.drag(15));  // YouTube applying a press in a later task, the next one first
  press('ArrowDown',undefined,{repeat:true});await applied();await applied();
  assert.deepEqual(sent(),[['volume',77,true],['volume',67,false],['volume',63,true],['volume',58,true],
    ['volume',53,true]]);
});

test('while YouTube plays its own ad its controls are its own: no write back, the next take reads them afresh',
  async t=>{
  const p=await endSession(t,'detached');
  youtubeSound(p,1,true);
  Object.assign(p.host,{mode:'attached',volume:79,muted:false});
  await chooseLocation(p,'In the page',{...p.host});
  assert.deepEqual(youtubeNow(p),[50,false]);
  await p.poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_B);
  p.player.classList.add('ad-showing');
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
  p.video.currentTime=0;await p.video.play();await settle();
  assert.deepEqual(youtubeNow(p),[1,true]);
  const before=sounds(p).length;
  p.player.unMute();await settle();
  assert.deepEqual(youtubeNow(p),[5,false],'YouTube\'s own unmute, its raise to 5 included');
  p.player.drag(30);await settle();                      // the viewer's own level for YouTube, during the ad
  p.setHook(m=>{
    if(m.type==='connect') Object.assign(p.host,{video:'Ab3_dE5-gH7',ended:false,end:'',position:0,paused:false,
      playId:'b'.repeat(32)});
    return {...p.host};
  });
  adEndsAndContentStarts(p);await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').length,2);
  assert.deepEqual(youtubeNow(p),[50,false],'the follow takes the controls again');
  assert.deepEqual(sounds(p).slice(before),[],'nothing of the ad goes to the player');
  p.el('back').click();await settle();
  assert.deepEqual(youtubeNow(p),[30,false],'read afresh at the follow');
});

test('a session restored during an ad, after the desktop video finished, writes nothing onto YouTube\'s player',
  async t=>{
  const p=page(URL_A,{navigation:'reload',sessionActive:true});t.after(()=>p.w.close());
  const log=youtubeSound(p,50,false);
  p.w.document.getElementById('movie_player').classList.add('ad-showing');
  p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',duration:104,position:104,paused:true,
    ended:true,end:'finished',volume:15,muted:true,playId:'a'.repeat(32)});
  await settle();await settle();
  assert.ok(p.calls.some(m=>m.type==='status'));
  assert.match(p.el('note').textContent,/ad/i);
  assert.deepEqual(log,[]);assert.deepEqual(youtubeNow(p),[50,false]);
});

test('YouTube\'s own low level comes back as it was, after an unmute in the page',async()=>{
  const p=page();await settle();
  try {
    const log=youtubeSound(p,1,true);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
    p.el('connect').click();await settle();
    p.w.document.getElementById('movie_player').press();await settle();
    assert.deepEqual(sounds(p),[['mute',false]]);
    assert.deepEqual(youtubeNow(p),[1,false]);
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[1,false]);
    assert.equal(log.at(-1)[1],1);
  } finally {p.dom.window.close();}
});

test('a write YouTube\'s player does not take is not read later as the viewer\'s move',async()=>{
  // What YouTube holds after a write is read from it, not assumed: here its player takes no write (no setters).
  const p=page();await settle();
  try {
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:15,muted:true});
    p.el('connect').click();await settle();
    p.slider.setAttribute('aria-valuenow','100');await settle();       // YouTube refreshing its unchanged slider
    assert.deepEqual(sounds(p),[]);
  } finally {p.dom.window.close();}
});

test('repeated switches at low volumes send nothing back and put YouTube\'s own back',async()=>{
  const p=page();await settle();
  try {
    youtubeSound(p,50,false);
    const reply={ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',paused:true,volume:1,muted:false};
    p.setResponse(reply);p.el('connect').click();await settle();
    for(const [volume,muted,level] of [[1,false,1],[5,true,1],[15,false,1],[21,false,1],[100,false,100]]) {
      await chooseLocation(p,'In the page',{...reply,mode:'attached',volume,muted});
      assert.deepEqual(youtubeNow(p),[level,muted]);
      await chooseLocation(p,'Detached window',{...reply,volume,muted});
    }
    assert.deepEqual(sounds(p),[]);
    p.el('back').click();await settle();
    assert.deepEqual(youtubeNow(p),[50,false]);
  } finally {p.dom.window.close();}
});

test('no write of YouTube\'s sound while the end-of-video tail plays',async t=>{
  const p=await endSession(t,'detached');
  const log=youtubeSound(p,100,false);
  await p.poll({ended:true});                            // the desktop video ended: the page plays its last moment
  assert.equal(p.video.muted,true);
  Object.assign(p.host,{mode:'attached',muted:false});
  await chooseLocation(p,'In the page',{...p.host});
  assert.deepEqual(log,[]);assert.equal(p.video.muted,true);
});

test('a video that follows in the page shows the player\'s sound on YouTube\'s new controls',async()=>{
  const p=page(URL_A,{});await settle();
  try {
    const log=youtubeSound(p,100,false);
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:false,volume:72,muted:false});
    p.el('connect').click();await settle();
    p.w.document.getElementById('movie_player').drag(100);   // a page load's new controls at YouTube's own
    log.length=0;
    p.w.history.pushState({},'',URL_B);                  // YouTube plays the next video in the page
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'Ab3_dE5-gH7',paused:false,volume:72,muted:false});
    await p.tick();await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect').length,2);
    assert.equal(p.slider.getAttribute('aria-valuenow'),'38');
    assert.deepEqual(sounds(p),[]);
  } finally {p.dom.window.close();}
});

test('the worker passes no page sound with a switch of the playback location',async()=>{
  const b=background();
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  await b.send({type:'connect',url:URL_A,position:0,speed:1});
  await b.send({type:'mode',video:'aqz-KE-bpKQ',value:'attached',volume:42,muted:false});
  const mode=b.messages.filter(m=>m.action==='mode').at(-1);
  assert.equal(mode.value,'attached');assert.equal('volume' in mode,false);assert.equal('muted' in mode,false);
});

test('page-audio sets YouTube\'s sound and answers with the one it had',async t=>{
  const p=page(URL_A,{});
  t.after(()=>p.w.close());await settle();
  const site=p.w.document.getElementById('movie_player'), shown=[];
  let level=50, muted=false;
  Object.assign(site,{getVolume:()=>level,isMuted:()=>muted,setVolume:l=>{shown.push(['volume',l]);level=l;},
    mute:()=>{shown.push(['mute']);muted=true;},unMute:()=>{shown.push(['unmute']);muted=false;}});
  const set=detail=>{
    let answer;const take=e=>{answer=JSON.parse(e.detail);};
    p.w.document.addEventListener('luxacris-sound',take);
    p.w.document.dispatchEvent(new p.w.CustomEvent('luxacris-sound-set',{detail}));
    p.w.document.removeEventListener('luxacris-sound',take);return answer;
  };
  assert.deepEqual(set(JSON.stringify({level:12,muted:true})),{level:50,muted:false});
  assert.deepEqual(set(JSON.stringify({muted:false})),{level:12,muted:true},'a mute alone');
  assert.deepEqual(set(JSON.stringify({level:30,muted:false})),{level:12,muted:false},'a mute that is already so');
  // the mute first: YouTube's unMute raises a low level to its least
  assert.deepEqual(shown,[['mute'],['volume',12],['unmute'],['volume',30]]);
  delete site.getVolume;
  assert.equal(set(JSON.stringify({level:20})),null,'a player without the API');
  assert.equal(set('not json'),null);
});

// The menu's Output device (popup.js, background.js outputDevice): the player's own page of devices, by name, in the
// extension's own page alone.
test('the menu lists the desktop player\'s output devices by name and sets one there',async()=>{
  const rows=chosen=>[['auto','System default','HDMI TV'],['wasapi/{tv}','HDMI TV (HDMI Audio)',''],
    ['wasapi/{phones}','Headphones (USB Audio)','']]
    .map(([device,title,value])=>({kind:'choice',title,value,checked:device===chosen,change:{device}}));
  const asked=[];
  const p=processingPopup({answer:m=>m.type==='outputDevice' ? (asked.push(m),{ok:true,rows:rows(m.value || 'auto')}) : undefined});
  try {
    await flush();
    const list=p.$('device'), inputs=()=>[...list.querySelectorAll('input')];
    assert.deepEqual(inputs().map(i=>[i.value,i.parentElement.textContent,i.checked]),[['auto','System default · HDMI TV',true],
      ['wasapi/{tv}','HDMI TV (HDMI Audio)',false],['wasapi/{phones}','Headphones (USB Audio)',false]]);
    assert.equal(list.querySelector('legend').textContent,'Output device');
    assert.equal(list.disabled,false);assert.equal(p.$('device-state').hidden,true);
    const picked=inputs()[2];
    picked.focus();picked.click();await flush();
    assert.equal(inputs()[2],picked,'each device keeps its radio');
    assert.equal(picked.checked,true);assert.equal(p.dom.window.document.activeElement,picked,'the focus stays');
    picked.click();await flush();                       // the checked one again: its output reopens where it did not open
    assert.equal(JSON.stringify(asked),JSON.stringify([{type:'outputDevice'},{type:'outputDevice',value:'wasapi/{phones}'},
      {type:'outputDevice',value:'wasapi/{phones}'}]));
  } finally {p.dom.window.close();}
  const closed='The desktop player is closed. Turn on the switch to start it again.';
  const q=processingPopup({answer:m=>m.type==='outputDevice' ? {ok:false,error:closed} : undefined});
  try {
    await flush();
    assert.equal(q.$('device').disabled,true);assert.equal(q.$('device-state').hidden,false);
    assert.equal(q.$('device-state').textContent,closed);
  } finally {q.dom.window.close();}
});

test('the worker gives the player\'s output devices to the extension\'s menu alone',async()=>{
  const b=background();
  b.setResponse(msg=>['devices','device'].includes(msg.action) ? {ok:true,rows:[{title:'System default',change:{device:'auto'}}]}
    : {ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  const menu={id:'ext',url:'chrome-extension://id/popup.html'};
  const reply=await b.sendAs({type:'outputDevice'},menu);
  assert.equal(reply.ok,true);assert.equal(reply.rows[0].title,'System default');
  assert.deepEqual(b.messages.map(m=>m.action),['devices']);
  assert.equal(b.disconnects(),1,'a connection opened for it alone closes after it');
  await b.sendAs({type:'outputDevice',value:'wasapi/{phones}'},menu);
  assert.deepEqual([b.messages.at(-1).action,b.messages.at(-1).value],['device','wasapi/{phones}']);
  // A YouTube tab, another page of the extension, or no page of it: nothing is asked.
  for(const sender of [{id:'ext',tab:{id:1},url:URL_A,frameId:0},{id:'ext',url:'chrome-extension://id/other.html'},
    {id:'ext',url:'https://www.youtube.com/popup.html'}])
    assert.equal((await b.sendAs({type:'outputDevice'},sender)).ok,false);
  assert.equal(b.messages.length,2);
  // While a tab plays in the player the connection stays.
  await b.send({type:'connect',url:URL_A});
  const before=b.disconnects();
  await b.sendAs({type:'outputDevice'},menu);
  assert.equal(b.disconnects(),before);
});

// The menu's New versions (popup.js, native_host.versions): the local player's Video ▸ New versions page as the host
// words it, with its switch (one setting for both players) and Download; hidden where the worker or the host answers
// nothing.
const RELEASE='https://github.com/luxacris/luxacris/releases/tag/v1.0.2';
const versionsView=(on,extra={})=>({ok:true,title:'New versions',on,reason:'',warning:'',version:'1.0.1',
  status:on ? 'Version 1.0.2 is out. You have 1.0.1.' : 'Off: nothing is checked.',switch:'Tell me about new versions',
  note:'Once a day the player asks GitHub for the latest release.',tip:'Open the release page in your browser',
  download:on ? RELEASE : null,...extra});
test('the menu shows New versions as the local player\'s page: its line, switch, Download and note',async()=>{
  const asked=[],opened=[];
  const p=processingPopup({answer:m=>m.type==='versions' ? (asked.push(m),versionsView('value' in m ? m.value : true)) : undefined});
  p.dom.window.chrome.tabs.create=async query=>{opened.push(query.url);};
  try {
    await flush();
    const button=p.$('versions-switch'),text=id=>p.$(id).textContent;
    assert.equal(p.$('versions').hidden,false);
    assert.deepEqual([text('versions-title'),text('versions-status'),text('versions-label'),text('versions-note')],
      ['New versions','Version 1.0.2 is out. You have 1.0.1.','Tell me about new versions',
        'Once a day the player asks GitHub for the latest release.']);
    assert.equal(button.getAttribute('aria-checked'),'true');assert.equal(button.disabled,false);
    assert.equal(p.$('download').hidden,false);assert.equal(p.$('download').title,'Open the release page in your browser');
    assert.equal(p.$('older').hidden,true);assert.equal(p.$('versions-warning').hidden,true);
    p.$('download').click();
    assert.deepEqual(opened,[RELEASE],'the release page, in a new tab');
    button.click();await flush();
    assert.equal(button.getAttribute('aria-checked'),'false');
    assert.equal(text('versions-status'),'Off: nothing is checked.');assert.equal(p.$('download').hidden,true);
    button.click();await flush();
    assert.equal(JSON.stringify(asked),JSON.stringify([{type:'versions'},{type:'versions',value:false},{type:'versions',value:true}]));
    assert.equal(button.getAttribute('aria-checked'),'true');assert.equal(p.$('download').hidden,false);
  } finally {p.dom.window.close();}
  // Off where this build cannot check: the switch greyed, the line says why; a change Windows did not keep, a Warning.
  const warning='Windows could not save this change, so it is not kept. The switch shows the setting in use.';
  const q=processingPopup({answer:m=>m.type==='versions' ? versionsView(false,{reason:'only in the installed player',
    status:'Off: only in the installed player.',warning}) : undefined});
  try {
    await flush();
    assert.equal(q.$('versions-switch').disabled,true);assert.equal(q.$('versions-switch').getAttribute('aria-checked'),'false');
    assert.equal(q.$('versions-status').textContent,'Off: only in the installed player.');
    assert.equal(q.$('versions-warning').hidden,false);assert.equal(q.$('versions-warning').textContent,`Warning: ${warning}`);
  } finally {q.dom.window.close();}
  // A host from before (it refuses the request), or a worker from before (it answers the menu with an error): hidden.
  for(const reply of [{ok:false,error:'Unsupported browser action.'},{ok:false,error:'Only a YouTube tab can control the desktop player.'}]) {
    const r=processingPopup({answer:m=>m.type==='versions' ? reply : undefined});
    try { await flush(); assert.equal(r.$('versions').hidden,true); } finally {r.dom.window.close();}
  }
});

// This extension older than the player, in the menu (popup.js, shared.js olderStep): the menu runs the code in the
// extension's folder while the worker keeps what the browser loaded, so it reads the loaded manifest and the folder's
// itself, beside a worker from before that answers it nothing; the player's version from the host for a folder of the
// viewer's own. Never in Firefox, whose signed add-on Firefox updates.
test('the menu says this extension is older than the player, and the step that brings it up to date',async()=>{
  const reload='click Reload on its card in the browser\'s extensions page, then refresh YouTube.';
  const replace='replace its folder with the new version\'s, then click Reload on its card in the browser\'s extensions page and refresh YouTube.';
  const before={ok:false,error:'Only a YouTube tab can control the desktop player.'};
  for(const [name,loaded,folder,reply,firefox,said] of [
      ['the folder replaced, a worker from before','1.0.1','1.0.2',before,false,`This extension (1.0.1) is older than the version in its folder (1.0.2): ${reload}`],
      ['the player\'s own folder replaced','1.0.1','1.0.2',versionsView(true,{version:'1.0.2'}),false,`This extension (1.0.1) is older than the desktop player (1.0.2): ${reload}`],
      ['a folder of the viewer\'s own replaced first','1.0.1','1.0.2',versionsView(true,{version:'1.0.1'}),false,`This extension (1.0.1) is older than the version in its folder (1.0.2): ${reload}`],
      ['the folder replaced, the player newer still','1.0.1','1.0.2',versionsView(true,{version:'1.0.3'}),false,`This extension (1.0.1) is older than the version in its folder (1.0.2): ${reload}`],
      ['a folder of the viewer\'s own','1.0.1','1.0.1',versionsView(true,{version:'1.0.2'}),false,`This extension (1.0.1) is older than the desktop player (1.0.2): ${replace}`],
      ['a folder of the viewer\'s own, a worker from before','1.0.1','1.0.1',before,false,''],
      ['up to date','1.0.2','1.0.2',versionsView(true,{version:'1.0.2'}),false,''],
      ['newer than the player','1.0.10','1.0.10',versionsView(true,{version:'1.0.9'}),false,''],
      ['a shorter version','1.0','1.0.1',before,false,`This extension (1.0) is older than the version in its folder (1.0.1): ${reload}`],
      ['a folder that does not read','1.0.1',null,versionsView(true,{version:'1.0.2'}),false,''],
      ['Firefox','1.0.1','1.0.2',versionsView(true,{version:'1.0.3'}),true,'']]) {
    const p=processingPopup({loaded,folder,firefox,answer:m=>m.type==='versions' ? reply : undefined});
    try {
      await flush();
      assert.equal(p.$('older').hidden,!said,name);
      if(said) assert.equal(p.$('older').textContent,said,name);
    } finally {p.dom.window.close();}
  }
});

// Private windows: the switch shows there only once the browser allows the extension there, which the menu says
// where it does not, in the words of the browser it runs in.
test('the menu says how to allow the extension in private windows, in its browser\'s words, while the browser does not',async()=>{
  const where='Details on its card in the browser\'s extensions page, then';
  const EDGE='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0';
  const CHROME='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36';
  for(const [firefox,agent,allowed,words] of [
      [false,EDGE,false,`In InPrivate windows the switch shows once you allow this extension there: ${where} Allow in InPrivate.`],
      [false,CHROME,false,`In incognito windows the switch shows once you allow this extension there: ${where} Allow in Incognito.`],
      [true,CHROME,false,'In private windows the switch shows once you allow this add-on there: open it in about:addons and set Run in Private Windows to Allow.'],
      [false,EDGE,true,null]]) {
    const c=processingChrome({});
    c.chrome.extension={isAllowedIncognitoAccess:async()=>allowed};
    const p=processingPopup({firefox},c);
    Object.defineProperty(p.dom.window.navigator,'userAgent',{value:agent});   // read once the browser answers
    try {
      await flush();
      assert.equal(p.$('private').hidden,allowed);
      if(words) assert.equal(p.$('private').textContent,words);
    } finally {p.dom.window.close();}
  }
});

test('the worker passes the menu\'s New versions and its switch to the host, for the menu alone',async()=>{
  const b=background();
  b.setResponse(msg=>msg.action==='versions' ? versionsView(msg.value ?? true) : {ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  const menu={id:'ext',url:'chrome-extension://id/popup.html'};
  const asked=()=>{const {requestId:_,...message}=b.messages.at(-1);return message;};
  assert.equal((await b.sendAs({type:'versions'},menu)).status,'Version 1.0.2 is out. You have 1.0.1.');
  assert.deepEqual(asked(),{action:'versions'});
  assert.equal(b.disconnects(),1,'a connection opened for it alone closes after it');
  assert.equal((await b.sendAs({type:'versions',value:false},menu)).on,false);
  assert.deepEqual(asked(),{action:'versions',value:false});
  await b.sendAs({type:'versions',value:'off'},menu);
  assert.deepEqual(asked(),{action:'versions'},'a switch is only true or false');
  // A YouTube tab, or another page of the extension: nothing is asked.
  const count=b.messages.length;
  for(const sender of [{id:'ext',tab:{id:1},url:URL_A,frameId:0},{id:'ext',url:'chrome-extension://id/other.html'}])
    assert.equal((await b.sendAs({type:'versions',value:true},sender)).ok,false);
  assert.equal(b.messages.length,count);
});

// This extension older than the player, for the page (background.js, olderLine): at a switch-on taken, from the loaded
// manifest, the folder's and the player's version a status gives (the host's, a player running or not), in words
// without a version number; none in Firefox, none once its Close is kept for this loaded version in the browser session.
test('a switch-on gives the page the older-extension line, until its Close in this browser session',async()=>{
  const step='click Reload on its card in the browser\'s extensions page, then refresh YouTube.';
  const reload=`This extension is older than the desktop player: ${step}`;
  const folderNewer=`This extension is older than the version in its folder: ${step}`;
  const replace='This extension is older than the desktop player: replace its folder with the new version\'s, then click Reload on its card in the browser\'s extensions page and refresh YouTube.';
  const closed={ok:false,error:'The desktop player is closed. Turn on the switch to start it again.'};
  for(const [name,folder,status,firefox,said] of [['the folder replaced','1.0.2',{ok:true,version:'1.0.2'},false,reload],
      ['a folder of the viewer\'s own','1.0.1',{ok:true,version:'1.0.2'},false,replace],
      ['a folder of the viewer\'s own replaced first','1.0.2',{ok:true,version:'1.0.1'},false,folderNewer],
      ['a folder that cannot be read now','null',{ok:true,version:'1.0.2'},false,''],
      ['no player yet','1.0.1',{...closed,version:'1.0.2'},false,replace],
      ['up to date','1.0.1',{ok:true,version:'1.0.1'},false,''],['a host from before','1.0.1',{ok:true},false,''],
      ['Firefox','1.0.2',{ok:true,version:'1.0.2'},true,'']]) {
    const b=background({folder:folder==='null' ? null : folder,firefox});
    b.setResponse(msg=>msg.action==='status' ? status : {ok:true,loaded:true,video:'aqz-KE-bpKQ'});
    const reply=await b.send({type:'connect',url:URL_A});
    assert.equal(reply.ok,true,name);assert.equal(reply.older,said,name);
    if(!said) continue;
    assert.deepEqual({...await b.send({type:'olderClosed'})},{ok:true});
    assert.equal(b.storage.olderClosed,'1.0.1');
    assert.equal((await b.send({type:'connect',url:URL_A})).older,'',name+': closed for this loaded version');
    for(const key of Object.keys(b.storage)) delete b.storage[key];       // a new browser session
    assert.equal((await b.send({type:'connect',url:URL_A})).older,said,name+': a new browser session');
  }
});

test('Close on the page\'s notice of a new version goes to the host, for the release it named',async()=>{
  const b=background();
  b.setResponse(msg=>msg.action==='dismiss' ? {ok:true} : {ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  await b.send({type:'connect',url:URL_A});
  assert.equal((await b.send({type:'dismiss',value:'v1.0.2'})).ok,true);
  const {requestId:_,...asked}=b.messages.at(-1);
  assert.deepEqual(asked,{action:'dismiss',value:'v1.0.2'});
});

test('the worker passes the page sound to the host only when sent, within 0-100',async()=>{
  const b=background();
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  await b.send({type:'connect',url:URL_A,position:0,speed:1,volume:42,muted:false});
  let open=b.messages.filter(m=>m.action==='open').at(-1);
  assert.equal(open.volume,42);assert.equal(open.muted,false);
  await b.send({type:'connect',url:URL_A,position:0,speed:1});
  open=b.messages.filter(m=>m.action==='open').at(-1);
  assert.equal('volume' in open,false);assert.equal('muted' in open,false);
  await b.send({type:'connect',url:URL_A,position:0,speed:1,volume:250,muted:'yes'});
  open=b.messages.filter(m=>m.action==='open').at(-1);
  assert.equal(open.volume,100);assert.equal('muted' in open,false);
  await b.send({type:'connect',url:URL_A,position:0,speed:1,volume:'loud'});
  assert.equal('volume' in b.messages.filter(m=>m.action==='open').at(-1),false);
});

test('the worker passes the page\'s audio track to the host only when sent',async()=>{
  const b=background();
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  await b.send({type:'connect',url:URL_A,position:0,speed:1,audio:'de'});
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).audio,'de');
  await b.send({type:'connect',url:URL_A,position:0,speed:1});
  assert.equal('audio' in b.messages.filter(m=>m.action==='open').at(-1),false);
});

test('the worker passes the captions YouTube showed to the host only when sent',async()=>{
  const b=background();
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  for(const captions of ['off',{language:'de',generated:false}]) {
    await b.send({type:'connect',url:URL_A,position:0,speed:1,captions});
    assert.deepEqual(b.messages.filter(m=>m.action==='open').at(-1).captions,captions);
  }
  await b.send({type:'connect',url:URL_A,position:0,speed:1});
  assert.equal('captions' in b.messages.filter(m=>m.action==='open').at(-1),false);
});

test('the worker sends the caption size chosen on YouTube only where it differs from what it last read on that site in that profile, once the player has it',async()=>{
  const b=background();
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:'play-1'});
  const T=1796766373974, MOBILE='https://m.youtube.com/watch?v=aqz-KE-bpKQ';
  // A handoff from `url` with the page's caption reading (content.js captionChoice): what the host was sent of it,
  // [step, when YouTube saved it], or null.
  const hand=async(caption,tab={},url=URL_A,more={})=>{
    await b.send({type:'connect',url,position:0,speed:1,...more,...(caption ? {caption} : {})},1,url,0,tab);
    const open=b.messages.filter(m=>m.action==='open').at(-1);
    return 'captionSize' in open || 'captionWritten' in open ? [open.captionSize,open.captionWritten] : null;
  };
  // What the extension keeps of a site's last reading in a store.
  const kept=(area=b.local,site='www.youtube.com')=>area['captionRead:'+site] && {...area['captionRead:'+site]};
  for(const [caption,sent,keeps,what] of [
    [{size:1,written:T},[1,T],{size:1},'a first reading'],
    [{size:1,written:T+1},null,{size:1},'the same size saved again: another option changed'],
    [{size:0,written:T+2},[0,T+2],{size:0},'100 % chosen'],
    [{size:'reset',written:T+3},[0,T+3],{size:'reset',written:T+3},"YouTube's Reset after 100 %, as its 100 %"],
    [{size:'reset',written:T+3},null,{size:'reset',written:T+3},'the same Reset handed off again'],
    [{size:'reset',written:T+4},[0,T+4],{size:'reset',written:T+4},'Reset pressed again: a newer empty record'],
    [{size:0,written:T+5},[0,T+5],{size:0},'100 % after Reset'],
    [{size:-1,written:T+6},[-1,T+6],{size:-1},'75 %'],
    [null,null,undefined,'no size kept on YouTube'],
    [{size:-1,written:T+7},[-1,T+7],{size:-1},'then 75 %: a first reading again'],
  ]) {
    assert.deepEqual(await hand(caption),sent,what);
    assert.deepEqual(kept(),keeps,what);
  }
  // Another video, opened in the page, reads the same record: nothing changed, nothing sent; an automatic follow
  // sends a size changed since.
  assert.deepEqual(await hand({size:-1,written:T+8},{},URL_B),null);
  assert.deepEqual(await hand({size:2,written:T+9},{},URL_A,{fromVideo:'Ab3_dE5-gH7',follow:'play-1'}),[2,T+9]);
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).follow,'play-1');
  // A handoff that fails leaves its reading unread: the next one sends it.
  b.setResponse({ok:false,error:'The desktop player is not running.'});
  assert.deepEqual(await hand({size:1,written:T+10}),[1,T+10]);
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:'play-1'});
  assert.deepEqual(await hand({size:1,written:T+11}),[1,T+11]);
  assert.deepEqual(await hand({size:1,written:T+12}),null);
  // YouTube keeps a record for each of its sites, and apart in a private window and in each Firefox container: each
  // read apart, a private window's only while the browser runs; one with none leaves the others' readings.
  assert.deepEqual(await hand(null,{},MOBILE),null);
  assert.deepEqual(await hand({size:1,written:T+13}),null);
  assert.deepEqual(await hand({size:1,written:T+13},{},MOBILE),[1,T+13]);
  assert.deepEqual(await hand({size:1,written:T+14},{incognito:true}),[1,T+14]);
  assert.deepEqual(kept(b.storage),{size:1});
  assert.deepEqual(await hand(null,{incognito:true}),null);
  assert.deepEqual(await hand({size:1,written:T+15},{cookieStoreId:'firefox-container-1'}),[1,T+15]);
  assert.deepEqual(await hand({size:1,written:T+16}),null);
  assert.deepEqual([kept(),kept(b.local,'m.youtube.com'),kept(b.local,'www.youtube.com:firefox-container-1'),
    kept(b.storage)],[{size:1},{size:1},{size:1},undefined]);
  // Only a step or Reset with a whole time after 1970: anything else is no reading.
  for(const caption of [{size:'2',written:T},{size:1.5,written:T},{size:null,written:T},{size:'Reset',written:T},
    {written:T},{size:1},{size:1,written:'5'},{size:1,written:1.5},{size:1,written:0},'reset',3])
    assert.deepEqual(await hand(caption),null,JSON.stringify(caption));
  assert.equal(kept(),undefined);
});

// page-audio.js in YouTube's world: YouTube's player as its API gives a track (the id on the track, or on an
// object the track holds), read for a handoff and set at a return.
// YouTube's player as page-audio.js reads it: a track's stream id holds its tags (base64 key-value pairs:
// acont, lang), the object it holds YouTube's id of the track ('de.3') and name; on the real page as seen
// signed out. Another track loads the media again, as YouTube's does, at the player's own time: a new source
// at once, ready when load() ends it, or (`reload` 'later') all of it at load().
const streamTags=(acont,lang)=>{
  const pair=(k,v)=>[0x0a,k.length+v.length+4,0x0a,k.length,...Buffer.from(k),0x12,v.length,...Buffer.from(v)];
  return Buffer.from([...pair('acont',acont),...pair('lang',lang)]).toString('base64url');
};
const ytTrack=(id,name,acont='dubbed')=>({id:`251;${streamTags(acont,id.split('.')[0])}`,Vb:{name,id,isDefault:false}});
function youtubePlayer(w,tracks,url=w.location.href,reload='at once') {
  const player=w.document.getElementById('movie_player'),video=w.document.querySelector('video');
  Object.assign(player,{tracks,current:tracks[0],set:[],url,time:30});
  player.getVideoUrl=()=>player.url;
  player.getAudioTrack=()=>player.current;
  player.getAvailableAudioTracks=()=>player.tracks;
  const media=(src,ready)=>{
    Object.defineProperty(video,'currentSrc',{value:src,configurable:true});
    Object.defineProperty(video,'readyState',{value:ready,configurable:true});
  };
  media('blob:media-0',1);
  const loaded=()=>media(`blob:media-${player.set.length}`,1);
  player.setAudioTrack=track=>{player.set.push(track);player.current=track;if(reload==='at once') media(`blob:media-${player.set.length}`,0);};
  player.load=()=>{loaded();video.currentTime=player.time;};
  return player;
}
const asked=(p,event='luxacris-audio-read',detail)=>{
  let got;const take=e=>{got=JSON.parse(e.detail);};
  p.w.document.addEventListener('luxacris-audio',take);
  p.w.document.dispatchEvent(detail===undefined ? new p.w.Event(event) : new p.w.CustomEvent(event,{detail}));
  p.w.document.removeEventListener('luxacris-audio',take);return got;
};

test('page-audio names the track YouTube plays as the desktop player does and sets the one asked',async t=>{
  const tracks={held:[ytTrack('en-US.4','English (US) original','original'),ytTrack('de.3','German'),
    ytTrack('en.5','English (US) descriptive','descriptive')],own:[{id:'en-US.4',name:'English'},{id:'de.3',name:'German'},
    {id:'en.5',name:'English descriptive'}]};
  for(const shape of ['held','own']) await t.test(shape,async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,tracks[shape]);
    assert.deepEqual(asked(p),{url:URL_A,key:'en-US',name:tracks[shape][0].Vb?.name || 'English',captions:null});
    assert.deepEqual(asked(p,'luxacris-audio-set','de'),{url:URL_A,key:'de',name:'German',captions:null},
      'set, it answers what plays');
    assert.deepEqual(player.set,[tracks[shape][1]]);
    // The descriptive track by its stream's tag (the id names the language only); the name is the page's language's.
    const desc=shape==='held' ? 'en-desc' : 'en';
    assert.equal(asked(p,'luxacris-audio-set',desc).key,desc);
    assert.equal(player.current,tracks[shape][2]);
    for(const value of ['fr','',7]) asked(p,'luxacris-audio-set',value);     // one the page lacks, none
    assert.equal(player.set.length,2);
    for(const id of ['unknown','x.1','251;abc'])
      assert.deepEqual((player.current={id},asked(p)),{url:URL_A,key:'',name:'',captions:null},`${id} names no track`);
    delete player.getAudioTrack;
    assert.equal(asked(p),null,'a player without the API');
  });
});

test('page-audio reads the captions YouTube shows: their language, a translation\'s, automatic or not, or off',async()=>{
  const p=page(URL_A,{before:w=>w.eval(read('page-audio.js'))});
  try {
    await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German')]);
    let track;
    player.getOption=(module,option)=>module==='captions' && option==='track' ? track : undefined;
    for(const [shown,read,what] of [[{languageCode:'en',kind:'asr',vss_id:'a.en'},{language:'en',generated:true},'automatic'],
      [{languageCode:'de-DE',kind:'',vss_id:'.de-DE'},{language:'de-DE',generated:false},'a caption track'],
      [{languageCode:'en',kind:'asr',translationLanguage:{languageCode:'fr',languageName:'French'}},{language:'fr',generated:false},
        'translated: its language'],
      [{},'off','off'],[undefined,'off','no captions module'],[{languageCode:''},'off','no language']]) {
      track=shown;
      assert.deepEqual(asked(p).captions,read,what);
    }
    delete player.getOption;
    assert.equal(asked(p).captions,null,'a player without caption options to read');
  } finally {p.w.close();}
});

// YouTube's stored caption choice, as the real page keeps it once the viewer picks an option (signed out, Chrome
// and Edge): the choice's fields as JSON text in 'data', when it was made and until when it holds, in ms.
const captionKept=(data,creation=1796766373974,expiration=Date.now()+86400000)=>
  JSON.stringify({data:JSON.stringify(data),expiration,creation});
test('a handoff sends the caption size chosen in YouTube\'s caption options, or its Reset, and when YouTube saved them, read anew each time',async()=>{
  const p=page(URL_A);
  const store=p.w.localStorage,KEY='yt-player-caption-display-settings';
  const connects=()=>p.calls.filter(m=>m.type==='connect');
  try {
    await settle();
    const cases=[[null,null,'YouTube keeps no choice'],[captionKept({fontSizeIncrement:1}),[1,1796766373974],'a choice'],
      [captionKept({fontSizeIncrement:0},1796766400000),[0,1796766400000],'100 % chosen'],
      [captionKept({fontSizeIncrement:-1,color:'#ff0'},1796766410000),[-1,1796766410000],'75 % with a colour'],
      [captionKept({},1796766420000),['reset',1796766420000],"YouTube's Reset: an empty record, a reading of its own"],
      [captionKept({fontSizeIncrement:2},5,Date.now()-1000),null,'an expired choice'],
      [captionKept({},5,Date.now()-1000),null,'an expired Reset'],
      [captionKept({color:'#ff0'}),null,'another option chosen, not the size'],
      [captionKept({backgroundOpacity:0}),null,'another option chosen at zero'],
      [captionKept([]),null,'an empty list, no Reset'],
      [captionKept({fontSizeIncrement:'2'}),null,'not a whole step'],
      [JSON.stringify({data:JSON.stringify({fontSizeIncrement:1})}),null,'no time of the choice'],
      [JSON.stringify({data:JSON.stringify({fontSizeIncrement:1}),creation:'1796766430000'}),null,'a time as text'],
      ['{"data":',null,'a reading that fails']];
    for(const [kept,sent,what] of cases) {
      if(kept===null) store.removeItem(KEY);else store.setItem(KEY,kept);
      p.el('connect').click();await settle();
      const connect=connects().at(-1);
      // Only the size and its time go with a handoff, nothing else of YouTube's caption options.
      assert.deepEqual(connect.caption && {...connect.caption},sent ? {size:sent[0],written:sent[1]} : undefined,what);
      p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,duration:100,speed:1,paused:true});
      await p.tick();await settle();
      p.el('back').click();await settle();await p.tick();
    }
    assert.equal(connects().length,cases.length);
  } finally {p.w.close();}
});

test('a handoff carries the last track the page\'s own video played: during an ad too, and in a follow once its player has it',async t=>{
  await t.test('manual, then during an ad',async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German'),ytTrack('fr.3','French')]);
    p.el('connect').click();await settle();
    assert.equal(p.calls.find(m=>m.type==='connect').audio,'de');
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:75,duration:100,speed:1,paused:true,audio:'de'});
    await p.tick();await settle();
    p.el('back').click();await settle();await p.tick();
    player.current=player.tracks[1];await p.tick();       // French on the page, then an ad: its track is the ad's
    player.classList.add('ad-showing');player.current={id:'und.0'};
    p.el('connect').click();await settle();
    assert.equal(p.calls.filter(m=>m.type==='connect')[1].audio,'fr');
  });
  await t.test('an ad before anything of the video played',async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German')]);
    player.classList.add('ad-showing');
    p.el('connect').click();await settle();
    assert.equal('audio' in p.calls.find(m=>m.type==='connect'),false);
  });
  for(const loaded of [false,true]) await t.test(loaded ? 'a follow its player has' : 'a follow its player has not loaded',async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German'),ytTrack('fr.3','French')]);
    p.el('connect').click();await settle();
    p.w.history.pushState({},'',URL_B);
    player.current=player.tracks[1];
    if(loaded) player.url=URL_B;           // else it still has the video before: its track is that one's
    p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,speed:1,paused:false});
    await p.tick();await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.equal(opens.length,2);
    assert.equal(opens[1].audio,loaded ? 'fr' : undefined);
  });
});

test('the viewer\'s switch carries the captions YouTube showed; a video that follows, and a page without them, leave the player\'s own',async t=>{
  for(const [shown,sent] of [[{languageCode:'en',kind:'asr'},{language:'en',generated:true}],[{},'off'],[null,undefined]])
  await t.test(JSON.stringify(shown),async()=>{
    const p=page(URL_A,{before:w=>w.eval(read('page-audio.js'))});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German')]);
    if(shown) player.getOption=()=>shown;
    p.el('connect').click();await settle();
    const captions=p.calls.find(m=>m.type==='connect').captions;
    assert.deepEqual(captions && typeof captions==='object' ? {...captions} : captions,sent);
    if(!shown) return;
    p.w.history.pushState({},'',URL_B);
    player.url=URL_B;
    p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,speed:1,paused:false});
    await p.tick();await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.equal(opens.length,2);
    assert.equal('captions' in opens[1],false,'a follow: the player keeps the viewer\'s last choice');
  });
});

test('an answer from YouTube\'s world that is not captions as YouTube shows them sends none',async()=>{
  for(const captions of [{language:5,generated:true},{language:'en'},{generated:false},'on',['en',true],null]) {
    const answer=w=>w.document.addEventListener('luxacris-audio-read',()=>w.document.dispatchEvent(
      new w.CustomEvent('luxacris-audio',{detail:JSON.stringify({url:URL_A,key:'',name:'',captions})})));
    const p=page(URL_A,{before:answer});
    try {
      await settle();p.el('connect').click();await settle();
      assert.equal('captions' in p.calls.find(m=>m.type==='connect'),false,JSON.stringify(captions));
    } finally {p.w.close();}
  }
});

test('a return sets the page\'s track first and its time, speed and pause once the page plays that track again',async t=>{
  await t.test('the track the page plays',async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German'),ytTrack('fr.3','French')]);
    p.el('connect').click();await settle();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:75,duration:100,speed:1,paused:true,audio:'de'});
    await p.tick();await settle();
    p.el('back').click();await settle();
    assert.deepEqual([player.set,p.video.currentTime],[[],75],'nothing to set: the time at once');
  });
  for(const paused of [false,true]) for(const reload of ['at once','later'])
  await t.test(`${paused ? 'paused' : 'playing'}, the media loaded again ${reload}`,async()=>{
    const p=page(URL_A,{});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German'),ytTrack('fr.3','French')],URL_A,reload);
    p.el('connect').click();await settle();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:75,duration:100,speed:2,paused,audio:'fr'});
    await p.tick();await settle();
    p.el('back').click();await settle();
    assert.deepEqual(player.set,[player.tracks[1]]);
    assert.notEqual(p.video.currentTime,75,'the time waits for the media YouTube loads with the track');
    assert.match(p.el('note').textContent,/Restoring browser playback/);
    await p.tick();
    assert.notEqual(p.video.currentTime,75);
    player.load();await p.tick();await settle();
    assert.deepEqual([p.video.currentTime,p.video.playbackRate,p.playing()],[75,2,!paused]);
    assert.equal(p.el('note').textContent,`Browser playback restored where the desktop player was${paused ? ', paused' : ''}.`);
  });
});

test('a return the page\'s player does not take the track of goes on at the time and says what the page plays',async t=>{
  const cases=[['not on the page','es',true],['not on the page, playing','es',false],
    ['taken, never loaded again','fr',true],['taken, then back to German','fr',true]];
  for(const [kind,audio,paused] of cases) await t.test(kind,async()=>{
    let now=10000;
    const p=page(URL_A,{before:w=>{w.Date.now=()=>now;}});
    t.after(()=>p.w.close());await settle();
    const player=youtubePlayer(p.w,[ytTrack('de.3','German'),ytTrack('fr.3','French')]);
    const taken=kind.startsWith('taken');
    if(taken) player.setAudioTrack=track=>{player.current=track;};
    p.el('connect').click();await settle();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:75,duration:100,speed:1,paused,audio});
    await p.tick();await settle();
    p.el('back').click();await settle();
    if(taken) {
      await p.tick();
      assert.notEqual(p.video.currentTime,75);
      if(kind==='taken, then back to German') player.current=player.tracks[0];
      now+=10000;await p.tick();await settle();
    }
    assert.deepEqual([p.video.currentTime,p.playing()],[75,!paused]);
    assert.equal(p.el('note').textContent,`Browser playback restored where the desktop player was${paused ? ', paused' : ''}.`+
      (kind==='taken, never loaded again' ? '' : ' The page plays German, not the track you heard.'));
  });
});

test('failed connection restores browser audio and exposes a retry',async()=>{
  const p=page(); await settle();
  p.setResponse({ok:false,error:'Host missing'});
  p.el('connect').click();await settle();
  assert.equal(p.video.muted,false);
  assert.equal(p.playing(),true);
  assert.equal(p.el('connect').hidden,false);
  assert.match(p.el('note').textContent,/Host missing/);
  p.dom.window.close();
});

test('controls mount once through navigation and expose picture and location settings',async()=>{
  const p=page('https://www.youtube.com/');await settle();
  assert.equal(p.w.document.querySelectorAll('.luxacris-toggle').length,1);
  p.w.history.pushState({},'',URL_A);await p.tick();
  assert.equal(p.w.document.querySelectorAll('[data-luxacris]').length,0);
  assert.equal(p.w.document.querySelectorAll('.luxacris-toggle').length,1);
  p.dom.window.close();
});


test('YouTube play controls are forwarded',async()=>{
  const p=page();await settle();
  p.el('connect').click();await settle();
  p.w.document.querySelector('.ytp-play-button').click();await settle();
  assert.equal(p.calls.find(m=>m.type==='pause').value,true);
  const mute=p.w.document.querySelector('.ytp-volume-icon');
  assert.equal(mute.querySelectorAll('.luxacris-transport-icon').length,0);
  assert.equal(p.w.document.querySelectorAll('.ytp-mute-button > .luxacris-transport-icon').length,0);
  mute.click();p.slider.setAttribute('aria-valuenow','0');await settle();
  assert.equal(p.video.muted,true);assert.equal(p.calls.some(m=>m.type==='volume'),false);
  assert.equal(p.calls.find(m=>m.type==='mute').value,true);
  assert.equal(p.w.document.getElementById('like').textContent,'Like');
  p.dom.window.close();
});

test('play presses reach the loaded player before the page learns its timeline',async t=>{
  let now=10000;
  const p=page(undefined,{before:w=>{w.Date.now=()=>now;}});t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',mode:'detached',paused:true,loading:true,loaded:false,duration:0,
    keys:{k:'pause',' ':'pause'}};
  p.setHook(msg=>{
    if(msg.type==='pause' && host.loaded) host.paused=msg.value;
    return {...host};
  });
  p.el('connect').click();await settle();await p.tick();
  const doc=p.w.document,play=doc.querySelector('.ytp-play-button'),start=p.calls.length;
  assert.match(play.querySelector('img').src,/\/play\.png$/);
  Object.assign(host,{loaded:true,loading:false,duration:100});
  now+=500;await p.tick();
  assert.equal(doc.querySelector('.luxacris-time').textContent,'— / —');
  for(const [input,paused] of [[play,false],[' ',true],['k',false],[p.video,true]]) {
    const key=typeof input==='string';
    const event=key ? new p.w.KeyboardEvent('keydown',{key:input,bubbles:true,cancelable:true})
      : new p.w.MouseEvent('click',{bubbles:true,cancelable:true});
    (key ? doc.body : input).dispatchEvent(event);await settle();
    assert.equal(event.defaultPrevented,true);assert.equal(host.paused,paused);
    assert.equal(play.title,paused?'Play (k)':'Pause (k)');
  }
  assert.deepEqual(p.calls.slice(start).map(m=>[m.type,m.video,m.value]),
    [false,true,false,true].map(value=>['pause',host.video,value]));
});

test('before the switch is answered a play press explains the wait on the picture',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  let finish;p.setHook(msg=>msg.type==='connect' ? new Promise(resolve=>finish=resolve) : {ok:true});
  const toggle=p.el('connect');
  toggle.dispatchEvent(new p.w.PointerEvent('pointerdown',{bubbles:true}));toggle.focus();toggle.click();await settle();
  const doc=p.w.document,play=doc.querySelector('.ytp-play-button'),start=p.calls.length,note=p.el('note');
  const space=new p.w.KeyboardEvent('keydown',{key:' ',bubbles:true,cancelable:true});
  toggle.dispatchEvent(space);assert.equal(space.defaultPrevented,true);assert.equal(note.textContent,play.title);
  assert.match(play.querySelector('img').src,/\/timer-outline\.png$/);
  assert.match(play.title,/Switching playback/);
  for(const input of [play,p.video,' ','k']) {
    note.hidden=true;
    if(typeof input==='string') doc.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:input,bubbles:true,cancelable:true}));
    else input.click();
    assert.equal(note.hidden,false);assert.equal(note.textContent,play.title);
  }
  finish({ok:true,video:'aqz-KE-bpKQ',mode:'detached',loaded:true,paused:true});
  await settle();
  assert.deepEqual(p.calls.slice(start),[]);
  assert.equal(play.title,'Play (k)');
});

test('refused play presses show the player’s reason and keep its confirmed pause state',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',mode:'detached',paused:true,loading:true,loaded:false};
  const reason='Playback is not ready yet. Try again when the video opens.';
  p.setHook(msg=>['pause','mute'].includes(msg.type) && !host.loaded ? {...host,ok:false,error:reason} : {...host});
  p.el('connect').click();await settle();
  const play=p.w.document.querySelector('.ytp-play-button'),note=p.el('note'),start=p.calls.length;
  play.click();play.click();await settle();
  assert.equal(note.hidden,false);assert.equal(note.textContent,reason);assert.equal(play.title,'Play (k)');
  play.click();p.w.document.querySelector('.ytp-mute-button button').click();await settle();
  assert.equal(play.title,'Play (k)','a mute request cannot take ownership of the play state');
  host.loaded=true;host.loading=false;
  play.click();await settle();
  assert.equal(note.hidden,true,'the accepted press clears the wait immediately');
  assert.deepEqual(p.calls.slice(start).map(m=>[m.type,m.value]),
    [['pause',false],['pause',true],['pause',false],['mute',true],['pause',false]]);
});

test('the opening timeline explains a click while time links, relative seeks and player keys go to the player',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',mode:'detached',position:12,paused:true,loading:true,loaded:false,
    duration:0,keys:{ArrowRight:'forward_5',m:'mute'}};
  p.setResponse(host);p.el('connect').click();await settle();
  const doc=p.w.document,bar=doc.querySelector('.luxacris-timeline'),start=p.calls.length;
  assert.equal(bar.getAttribute('aria-disabled'),'true');
  bar.click();assert.match(p.el('note').textContent,/Waiting for the desktop player’s timeline/);
  const a=doc.createElement('a');a.href=URL_A+'&t=35s';doc.body.append(a);a.click();await settle();
  for(const key of ['ArrowRight','m']) {
    doc.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true}));await settle();
  }
  assert.deepEqual(p.calls.slice(start).map(m=>[m.type,m.value]),[['seek',35],['seek',40],['mute',true]]);
});

test('the gear explains a pending switch and follows the current video through a reload',async t=>{
  let now=10000,finish;
  const p=page(undefined,{before:w=>{w.Date.now=()=>now;}});t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',loaded:true,speed:1};
  p.setHook(msg=>msg.type==='connect' ? new Promise(resolve=>finish=resolve) : {...host});
  p.el('connect').click();await settle();
  const doc=p.w.document,menu=doc.querySelector('.luxacris-menu');
  doc.querySelector('.ytp-settings-button').click();
  assert.equal(menu.hidden,false);assert.match(menu.textContent,/Switching playback/);
  assert.equal(menu.querySelector('button'),null);
  const c=new p.w.KeyboardEvent('keydown',{key:'c',bubbles:true,cancelable:true});
  doc.body.dispatchEvent(c);
  assert.equal(c.defaultPrevented,true);assert.match(p.el('note').textContent,/Switching playback/);
  finish({...host});await settle();
  menu.querySelector('[data-setting=speed]').click();
  assert.match(menu.textContent,/Normal/);
  Object.assign(host,{loaded:false,loading:true});now+=1000;await p.tick();
  assert.match(menu.textContent,/Opening in the desktop player/);assert.doesNotMatch(menu.textContent,/Normal/);
  Object.assign(host,{loaded:true,loading:false});now+=1000;await p.tick();
  assert.match(menu.textContent,/Normal/);assert.doesNotMatch(menu.textContent,/Opening/);
});

test('Escape leaves the page only to close its gear or exit detached fullscreen',async t=>{
  let finish;
  const p=page();t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',mode:'detached',loaded:true,fullscreen:false};
  p.setHook(msg=>msg.type==='session' ? {ok:true,mode:'detached'} :
    msg.type==='connect' ? new Promise(resolve=>finish=resolve) : {...host});
  p.w.dispatchEvent(new p.w.Event('focus'));await settle();
  p.el('connect').click();await settle();
  const doc=p.w.document,escape=()=>{
    const event=new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true});
    doc.body.dispatchEvent(event);return event.defaultPrevented;
  };
  assert.equal(escape(),false);
  finish({...host});await settle();
  assert.equal(escape(),false);
  doc.querySelector('.ytp-settings-button').click();assert.equal(escape(),true);
  assert.equal(doc.querySelector('.luxacris-menu').hidden,true);
  host.fullscreen=true;await p.tick();
  assert.equal(escape(),true);await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='fullscreen').map(m=>m.value),[false]);
});

test('the open gear keeps its navigation and K acts before the page learns the video has loaded',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',loaded:false,loading:true,paused:true,keys:{k:'pause',ArrowRight:'forward_5'}};
  p.setHook(msg=>{if(msg.type==='pause') host.paused=msg.value;return {...host};});
  p.el('connect').click();await settle();
  const doc=p.w.document,menu=doc.querySelector('.luxacris-menu');
  doc.querySelector('.ytp-settings-button').click();
  Object.assign(host,{loaded:true,loading:false});
  const press=key=>{
    const e=new p.w.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true});
    doc.activeElement.dispatchEvent(e);return e.defaultPrevented;
  };
  const first=doc.activeElement,start=p.calls.length;
  assert.equal(press('ArrowDown'),true);assert.notEqual(doc.activeElement,first);
  assert.equal(press('ArrowRight'),true);
  assert.equal(press(' '),false,'the focused row keeps its native activation');
  assert.equal(press('k'),true);await settle();
  assert.equal(menu.hidden,false);assert.equal(host.paused,false);
  assert.deepEqual(p.calls.slice(start).map(m=>[m.type,m.value]),[['pause',false]]);
});

test('a loaded status retires only the wait for playback',async t=>{
  let now=10000;
  const p=page(undefined,{before:w=>{w.Date.now=()=>now;}});t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',loaded:false,loading:true,paused:true};
  p.setHook(msg=>{
    if(msg.type==='pause') return {ok:false,loading:true,error:'Try again when the video opens.'};
    if(msg.type==='mute') return {ok:false,error:'The audio output is unavailable.'};
    return {...host};
  });
  p.el('connect').click();await settle();
  const doc=p.w.document,play=doc.querySelector('.ytp-play-button'),note=p.el('note');
  play.click();await settle();await p.tick();assert.match(note.textContent,/Try again/);assert.equal(note.hidden,false);
  Object.assign(host,{loaded:true,loading:false});now+=1000;await p.tick();
  assert.equal(note.hidden,true);
  Object.assign(host,{loaded:false,loading:true});now+=1000;await p.tick();play.click();await settle();
  doc.querySelector('.ytp-mute-button button').click();await settle();
  Object.assign(host,{loaded:true,loading:false});now+=1000;await p.tick();
  assert.equal(note.hidden,false);assert.equal(note.textContent,'The audio output is unavailable.');
});

test('an earlier refused speed leaves a newer speed in effect',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  const host={ok:true,video:'aqz-KE-bpKQ',loaded:false,loading:true,speed:1};
  let refuse;
  p.setHook(msg=>{
    if(msg.type==='speed' && !host.loaded) return new Promise(resolve=>refuse=resolve);
    if(msg.type==='speed') host.speed=msg.value;
    return {...host};
  });
  p.el('connect').click();await settle();
  const faster=()=>p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'>',bubbles:true}));
  faster();Object.assign(host,{loaded:true,loading:false});faster();await settle();
  refuse({ok:false,loading:true,error:'The video is opening.',speed:1});await settle();
  faster();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='speed').map(m=>m.value),[1.25,1.5,1.75]);
});

test('the timeline explains an unknown duration and offers neither a seek nor a preview',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  p.setResponse({ok:true,video:'aqz-KE-bpKQ',loaded:true,paused:true,position:30,duration:0});
  p.el('connect').click();await settle();
  const doc=p.w.document,bar=doc.querySelector('.luxacris-timeline'),reason='The video duration is unknown.';
  bar.getBoundingClientRect=()=>({left:0,width:100,top:60});
  assert.equal(bar.title,reason);assert.equal(bar.getAttribute('aria-valuetext'),reason);
  assert.equal(bar.getAttribute('aria-disabled'),'true');
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{clientX:50,bubbles:true}));
  assert.equal(doc.querySelector('.luxacris-preview').hidden,true);
  for(const name of ['pointerdown','pointerup','click'])
    bar.dispatchEvent(new p.w.MouseEvent(name,{clientX:50,bubbles:true,cancelable:true}));
  await settle();
  assert.equal(p.el('note').textContent,reason);
  assert.equal(p.calls.some(m=>m.type==='seek'),false);
});

test('volume, detached double-click and CC reach the player while its timeline is opening',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  p.setResponse({ok:true,video:'aqz-KE-bpKQ',mode:'detached',loaded:false,loading:true,volume:75,subtitle:2});
  p.el('connect').click();await settle();
  const cc=p.w.document.createElement('button');cc.className='ytp-subtitles-button';p.video.parentElement.append(cc);
  const start=p.calls.length;
  p.slider.setAttribute('aria-valuenow','12.5');await settle();
  p.video.dispatchEvent(new p.w.MouseEvent('dblclick',{bubbles:true,cancelable:true}));cc.click();await settle();
  assert.deepEqual(p.calls.slice(start).map(m=>[m.type,m.value]),[['volume',50],['fullscreen',true],['subtitle','no']]);
});

test('forwarded keys for the next video run independently of the previous video’s queue',async t=>{
  const p=page();t.after(()=>p.w.close());await settle();
  const old='aqz-KE-bpKQ',next='Ab3_dE5-gH7';
  const host={ok:true,video:old,loaded:false,loading:true,keys:{n:'next_chapter'}};
  let finish;
  p.setHook(msg=>msg.type==='key' && msg.video===old ? new Promise(resolve=>finish=resolve) : {...host});
  p.el('connect').click();await settle();
  const press=()=>p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'n',bubbles:true}));
  const videos=()=>p.calls.filter(m=>m.type==='key').map(m=>m.video);
  press();press();assert.deepEqual(videos(),[old]);
  p.w.history.pushState({},'',URL_B);host.video=next;await p.tick();await settle();
  press();await settle();assert.deepEqual(videos(),[old,next]);
  finish({ok:true,video:old});await settle();assert.deepEqual(videos(),[old,next]);
});

test('switch exposes stable accessible on/off state and survives failed handoff',async()=>{
  const p=page();await settle();
  const toggle=p.el('connect');
  assert.equal(toggle.getAttribute('role'),'switch');
  assert.equal(toggle.getAttribute('aria-label'),'Play with Lux Acris');
  assert.equal(toggle.getAttribute('aria-checked'),'false');
  let bubbled=0;
  p.w.document.addEventListener('keydown',()=>bubbled++);
  const space=new p.w.KeyboardEvent('keydown',{key:' ',bubbles:true,cancelable:true});
  toggle.dispatchEvent(space);await settle();
  assert.equal(bubbled,0); // YouTube must not also toggle browser playback.
  assert.equal(space.defaultPrevented,true);
  assert.equal(toggle.getAttribute('aria-checked'),'true'); // Space turns the switch itself
  toggle.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:' ',repeat:true,bubbles:true,cancelable:true}));
  await settle();
  assert.equal(toggle.getAttribute('aria-checked'),'true'); // a held Space turns it once
  assert.equal(p.calls.filter(m=>m.type==='disconnect').length,0);
  let upBubbled=0;
  p.w.document.addEventListener('keyup',()=>upBubbled++);
  const up=new p.w.KeyboardEvent('keyup',{key:' ',bubbles:true,cancelable:true});
  toggle.dispatchEvent(up);
  assert.equal(up.defaultPrevented,true); // the browser never presses it again on the keyup
  assert.equal(upBubbled,0);
  const enter=new p.w.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true});
  toggle.dispatchEvent(enter);
  assert.equal(bubbled,0);
  assert.equal(enter.defaultPrevented,true);       // pressed here: the browser would press a held Enter again
  await settle();
  assert.equal(toggle.disabled,false);
  assert.equal(toggle.getAttribute('aria-checked'),'false');
  p.setResponse({ok:false,error:'Host missing'});
  toggle.click();await settle();
  assert.equal(toggle.getAttribute('aria-checked'),'false');
  assert.equal(toggle.getAttribute('aria-busy'),'false');
  p.dom.window.close();
});


test("return while the page's player shows something else waits for the video before restoring its position",async()=>{
  const p=page();await settle();
  const player=p.w.document.querySelector('#movie_player');player.classList.add('ad-showing');
  Object.defineProperty(p.video,'readyState',{value:1,configurable:true});
  Object.defineProperty(p.video,'duration',{value:20,configurable:true});
  p.el('connect').click();await settle();
  assert.equal(p.calls.find(m=>m.type==='connect').position,0);
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:75,duration:100,speed:2,paused:true});
  p.el('back').click();await settle();
  assert.equal(p.video.currentTime,42); // never seek the other timeline to 75 seconds: the page plays as it is
  assert.equal(p.playing(),true);
  player.classList.remove('ad-showing');await p.tick();
  assert.equal(p.video.currentTime,42); // the other timeline's metadata is still present
  Object.defineProperty(p.video,'duration',{value:100,configurable:true});
  await p.tick();
  assert.equal(p.video.currentTime,75);
  assert.equal(p.video.playbackRate,2);
  assert.equal(p.playing(),false);
  p.dom.window.close();
});

test("the page's own elements stay as the page shows them, and its timeline cannot overwrite the desktop player's",async()=>{
  const p=page();await settle();
  const now=Date.now();p.w.Date.now=()=>now;   // the clock interpolates from the last status (LuxAcris.livePosition)
  const doc=p.w.document,player=doc.querySelector('#movie_player');
  player.classList.add('ad-showing','ad-interrupting');
  const counter=doc.createElement('span');counter.className='ytp-ad-simple-ad-badge';counter.textContent='1 of 2';
  player.appendChild(counter);
  const notice=doc.createElement('div');notice.className='video-ads ytp-ad-module';player.appendChild(notice);
  const nativeTime=doc.querySelector('.ytp-time-display:not(.luxacris-time)'),nativeBar=doc.querySelector('.ytp-progress-bar-container');
  const nativeProgress=doc.querySelector('.ytp-play-progress');
  p.el('connect').click();await settle();
  const timeline=doc.querySelector('.luxacris-timeline'),time=doc.querySelector('.luxacris-time');
  // Nothing of the page's own is hidden but its time and progress bar, which the desktop player's replace.
  assert.notEqual(p.w.getComputedStyle(counter).display,'none');
  assert.notEqual(p.w.getComputedStyle(notice).display,'none');
  assert.equal(p.w.getComputedStyle(nativeTime).display,'none');
  assert.equal(p.w.getComputedStyle(nativeBar).display,'none');
  assert.equal(p.w.getComputedStyle(timeline).display,'block');
  assert.equal(time.textContent,'0:42 / 1:40');
  // Simulate YouTube updating its inline progress on every frame.
  for(let n=4;n<8;n++) {
    doc.querySelector('.ytp-time-current').textContent=`0:0${n}`;
    nativeProgress.style.transform=`scaleX(${n/20})`;
    await settle();
    assert.equal(time.textContent,'0:42 / 1:40');
    assert.equal(timeline.getAttribute('aria-valuemax'),'100');
    assert.equal(doc.querySelector('.luxacris-timeline-fill').style.transform,'scaleX(0.42)');
  }
  p.el('back').click();await settle();
  assert.equal(player.classList.contains('ad-showing'),true);
  assert.notEqual(p.w.getComputedStyle(counter).display,'none');
  assert.notEqual(p.w.getComputedStyle(nativeTime).display,'none');
  assert.notEqual(p.w.getComputedStyle(nativeBar).display,'none');
  assert.equal(p.w.getComputedStyle(timeline).display,'none');
  assert.equal(doc.querySelector('.ytp-time-current').textContent,'0:07');
  assert.equal(nativeProgress.style.transform,'scaleX(0.35)');
  p.dom.window.close();
});

test("while the desktop player opens, the page's video is only paused, also when the page's player resumes it",async()=>{
  const p=page();await settle();
  const player=p.w.document.querySelector('#movie_player');player.classList.add('ad-showing');
  let pauses=0,retries=0,finish;
  const pause=p.video.pause,play=p.video.play;
  // Model the page's controller resuming media after an external pause. Unlike the
  // simple media stub, play emits the real event consumed by hold().
  p.video.pause=()=>{
    pause();pauses++;
    if(retries++<3) queueMicrotask(()=>p.video.play());
  };
  p.video.play=async()=>{await play();p.video.dispatchEvent(new p.w.Event('play',{bubbles:true}));};
  p.setHook(msg=>msg.type==='connect'?new Promise(resolve=>finish=resolve):{ok:true});
  try {
    p.el('connect').click();await settle();
    assert.ok(pauses>=1,'The page video is paused');
    assert.equal(p.video.muted,false,'Never muted');
    finish({ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',position:0,duration:100,speed:1,paused:false});
    await settle();
    assert.equal(p.el('connect').getAttribute('aria-checked'),'true');
    assert.equal(p.playing(),false);
    assert.equal(p.video.muted,false);
    assert.notEqual(p.w.getComputedStyle(p.video).opacity,'0','Detached, the page shows its video as it is');
    p.video.pause=pause;p.video.play=play;
    player.classList.remove('ad-showing');await p.tick();
    assert.equal(p.playing(),false);
    assert.equal(p.video.muted,false);
  } finally {p.dom.window.close();}
});

test("a failed handoff removes the in-page picture and resumes the page's video as it was",async()=>{
  const p=page();await settle();
  let finish;p.setHook(msg=>msg.type==='connect'?new Promise(resolve=>finish=resolve):{ok:true});
  p.el('connect').click();await settle();
  try {
    assert.equal(p.w.getComputedStyle(p.video).opacity,'0');   // in the page: the desktop player's picture takes its place
    finish({ok:false,error:'Host missing'});await settle();
    assert.equal(p.video.muted,false);assert.equal(p.playing(),true);
    assert.notEqual(p.w.getComputedStyle(p.video).opacity,'0');
    assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
  } finally {p.dom.window.close();}
});

test('replaced player controls remount the owned timeline and release reveals native controls',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  const doc=p.w.document,old=doc.querySelector('#movie_player');
  const replacement=old.cloneNode(true);
  replacement.querySelectorAll('.luxacris-timeline,.luxacris-time,.luxacris-toggle,.luxacris-menu,.luxacris-note').forEach(e=>e.remove());
  old.replaceWith(replacement);await settle();
  assert.equal(old.classList.contains('luxacris-native-active'),false);
  assert.equal(replacement.querySelectorAll('.luxacris-timeline').length,1);
  assert.equal(replacement.querySelector('.luxacris-time').textContent,'0:42 / 1:40');
  p.deliver({type:'released'});await settle();
  assert.equal(replacement.classList.contains('luxacris-native-active'),false);
  assert.equal(p.w.getComputedStyle(replacement.querySelector('.luxacris-timeline')).display,'none');
  assert.notEqual(p.w.getComputedStyle(replacement.querySelector('.ytp-time-display:not(.luxacris-time)')).display,'none');
  p.dom.window.close();
});

test('loading and navigation do not display a stale content timeline, including detached mode',async()=>{
  const p=page();await settle();
  const doc=p.w.document,player=doc.querySelector('#movie_player');
  p.setResponse({ok:true,mode:'detached',loading:true,loaded:false,video:'aqz-KE-bpKQ'});
  p.el('connect').click();await settle();
  assert.equal(doc.querySelector('.luxacris-time').textContent,'— / —');
  assert.equal(doc.querySelector('.luxacris-timeline').getAttribute('aria-disabled'),'true');
  assert.notEqual(p.w.getComputedStyle(p.video).opacity,'0','Detached, the page shows its video as it is');
  p.w.history.pushState({},'','https://www.youtube.com/');await p.tick();
  assert.equal(player.classList.contains('luxacris-native-active'),false);
  p.dom.window.close();
});

test('owned controls retain native size and time padding and keep the thumb below the native surface',async()=>{
  const p=page();await settle();
  const doc=p.w.document,player=doc.querySelector('#movie_player');
  // Modern YouTube uses 40px buttons and 8px time padding in a 56px row.
  // Retain these native metrics instead of assigning a competing row height.
  const css=doc.createElement('style');
  css.textContent='.ytp-button{height:40px}.ytp-time-display{height:40px;padding:8px 5px;line-height:40px}'+
    '.ytp-fullscreen .ytp-button,.ytp-fullscreen .ytp-time-display{height:48px}';
  doc.head.appendChild(css);
  const nativeTime=doc.querySelector('.ytp-time-display:not(.luxacris-time)');
  const chapter=doc.createElement('button');chapter.textContent='Chapter title';nativeTime.after(chapter);
  p.el('connect').click();await settle();
  const time=doc.querySelector('.luxacris-time'),toggle=doc.querySelector('.luxacris-toggle');
  for(const fullscreen of [false,true]) {
    player.classList.toggle('ytp-fullscreen',fullscreen);
    const expected=fullscreen?'48px':'40px';
    assert.equal(p.w.getComputedStyle(toggle).height,expected);
    assert.equal(p.w.getComputedStyle(time).height,expected);
    assert.equal(p.w.getComputedStyle(time).paddingTop,'8px');
    assert.equal(p.w.getComputedStyle(time).paddingBottom,'8px');
  }
  assert.equal(time.nextElementSibling.className,'luxacris-chapter-button');
  assert.equal(time.nextElementSibling.nextElementSibling,nativeTime);
  assert.equal(nativeTime.nextElementSibling,chapter);
  const svg=doc.querySelector('.ytp-mute-button svg');
  assert.equal(p.w.getComputedStyle(svg).visibility,'visible');
  assert.notEqual(p.w.getComputedStyle(svg).display,'none'); // Preserve the volume button's layout slot.
  const timeline=p.w.getComputedStyle(doc.querySelector('.luxacris-timeline'));
  const thumb=p.w.getComputedStyle(doc.querySelector('.luxacris-timeline-thumb'));
  assert.ok(parseFloat(timeline.top)+parseFloat(thumb.top)>=-10,'thumb must fit inside the overlay transport strip');
  p.dom.window.close();
});

test('handoff of a finished browser video replays from the start instead of the final frame',async()=>{
  const p=page();await settle();p.video.pause();p.video.currentTime=100;
  Object.defineProperty(p.video,'ended',{value:true,configurable:true});
  p.el('connect').click();await settle();
  const open=p.calls.find(m=>m.type==='connect');
  assert.equal(open.position,0);
  assert.equal(open.pageStart,true);
  assert.equal(open.paused,false);
  p.dom.window.close();
});

test('manual handoff preserves pause; navigation through home keeps follow mode enabled',async()=>{
  const p=page();await settle();p.video.pause();
  p.el('connect').click();await settle();
  assert.equal(p.calls.find(m=>m.type==='connect').paused,true);
  p.w.history.pushState({},'','https://www.youtube.com/');await p.tick();
  assert.equal(p.video.muted,false);
  p.w.history.pushState({},'',URL_B);
  p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',paused:false,speed:1.5});
  await p.tick();
  assert.equal(p.calls.filter(m=>m.type==='connect').length,2);
  assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).paused,false);
  assert.equal(p.video.muted,false);
  p.dom.window.close();
});

test('a busy status keeps the session: the page asks again, and the end\'s stop still reaches the player',async t=>{
  const p=await endSession(t);
  await p.poll({ended:true});
  p.player.classList.add('ended-mode');await p.poll({});
  let late=true;
  p.setHook(msg=>msg.type==='status' && late ? (late=false,{...BUSY}) : {...p.host});
  await p.poll({});
  assert.equal(p.el('connect').getAttribute('aria-checked'),'true');
  assert.notEqual(p.el('note').textContent,BUSY.error);
  await p.poll({});
  assert.deepEqual(p.calls.filter(m=>m.type==='status' && 'upNext' in m).map(m=>m.upNext),[null,false,false]);
});

test('closing native playback restores the browser from the last good state',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:2});
  p.el('connect').click();await settle();
  p.setResponse({ok:false,error:'The player is closed'});
  await p.tick();
  assert.equal(p.video.currentTime,73);
  assert.equal(p.video.playbackRate,2);
  assert.equal(p.playing(),true);
  assert.equal(p.video.muted,false);
  assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
  p.dom.window.close();
});

// The page's own player after a long hold: its video may never load, or stall at the restored time.
function restoring(position=73,paused=false) {
  const p=page();
  let now=Date.now();p.w.Date.now=()=>now;
  const reloads=[];p.w.LuxAcris.reload=url=>reloads.push(url);
  return {p,reloads,later:ms=>{now+=ms;},
    async closeAt() {
      p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position,duration:100,paused,speed:2});
      p.el('connect').click();await settle();
      p.setResponse({ok:false,error:'The player is closed'});
      now+=1000;await p.tick();await settle();
      assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
    }};
}

test("a page video that does not load after the restore reloads the page at the player's time, once",async()=>{
  const r=restoring(73.6),{p,reloads}=r;await settle();
  Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
  await r.closeAt();
  assert.equal(p.video.currentTime,42);           // the restore waits for the video
  r.later(9999);await p.tick();
  assert.deepEqual(reloads,[]);
  r.later(1);await p.tick();
  assert.equal(reloads.length,1);
  const url=new URL(reloads[0]);
  assert.equal(url.searchParams.get('v'),'aqz-KE-bpKQ');
  assert.equal(url.searchParams.get('t'),'73s');
  assert.match(p.el('note').textContent,/did not play\. Reloading the page at 1:13/);
  r.later(30000);await p.tick();await p.tick();
  assert.equal(reloads.length,1);
  p.dom.window.close();
});

test('a timeline of another length waits as long, then reloads; an address start gives way to the time',async()=>{
  const r=restoring(),{p,reloads}=r;
  p.w.history.replaceState({},'',URL_A+'&start=5');await settle();
  Object.defineProperty(p.video,'duration',{value:20,configurable:true});
  await r.closeAt();
  r.later(9999);await p.tick();
  assert.deepEqual(reloads,[]);
  r.later(1);await p.tick();
  const url=new URL(reloads[0]);
  assert.equal(url.searchParams.get('start'),null);
  assert.equal(url.searchParams.get('t'),'73s');
  p.dom.window.close();
});

test('an ad before the restored video holds the time limit until it ends',async()=>{
  const r=restoring(),{p,reloads}=r;await settle();
  const player=p.w.document.querySelector('#movie_player');player.classList.add('ad-showing');
  await r.closeAt();
  Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
  for(let i=0;i<4;i++) {r.later(9000);await p.tick();}
  assert.deepEqual(reloads,[]);
  player.classList.remove('ad-showing');
  r.later(9999);await p.tick();
  assert.deepEqual(reloads,[]);
  r.later(1);await p.tick();
  assert.equal(reloads.length,1);
  p.dom.window.close();
});

test('a restored video that stays at its time while playing reloads the page there; one that plays does not',async()=>{
  for(const [name,after,reloaded] of [['stuck',v=>{},true],['plays',v=>{v.currentTime=74;},false],
    ['sought back',v=>{v.currentTime=20;},false],['paused',v=>{v.pause();},false]]) {
    const r=restoring(),{p,reloads}=r;await settle();
    await r.closeAt();
    assert.equal(p.video.currentTime,73,name);
    assert.equal(p.playing(),true,name);
    after(p.video);
    r.later(9999);await p.tick();
    assert.deepEqual(reloads,[],name);
    r.later(1);await p.tick();
    assert.equal(reloads.length,reloaded ? 1 : 0,name);
    if(reloaded) assert.equal(new URL(reloads[0]).searchParams.get('t'),'73s',name);
    assert.equal(p.w.sessionStorage.getItem('luxacris-paused'),null,name);   // a playing video's page plays
    r.later(20000);await p.tick();
    assert.equal(reloads.length,reloaded ? 1 : 0,name);
    p.dom.window.close();
  }
});

test('a restored video in error reloads the page at its time at once',async()=>{
  const r=restoring(),{p,reloads}=r;await settle();
  await r.closeAt();
  Object.defineProperty(p.video,'error',{value:{code:2},configurable:true});
  r.later(200);await p.tick();
  assert.equal(reloads.length,1);
  assert.equal(new URL(reloads[0]).searchParams.get('t'),'73s');
  p.dom.window.close();
});

test("the switch takes the page video's own time once it has one, else the restore's while it waits or watches",async()=>{
  const connected=p=>p.calls.filter(m=>m.type==='connect').at(-1).position;
  // Watched after the restore, the video fails and loses its time: the time playback came back at.
  {
    const r=restoring(),{p}=r;await settle();
    await r.closeAt();
    Object.defineProperty(p.video,'error',{value:{code:2},configurable:true});
    p.video.currentTime=0;
    p.el('connect').click();await settle();
    assert.equal(connected(p),73);
    p.dom.window.close();
  }
  // Watched and playing: its own time, the fresher.
  {
    const r=restoring(),{p}=r;await settle();
    await r.closeAt();
    p.video.currentTime=73.6;
    p.el('connect').click();await settle();
    assert.equal(connected(p),73.6);
    assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).pageStart,true);
    p.dom.window.close();
  }
  // It played on from the restore, then failed: its own time.
  {
    const r=restoring(),{p,reloads}=r;await settle();
    await r.closeAt();
    p.video.currentTime=95;r.later(200);await p.tick();
    r.later(60000);await p.tick();
    Object.defineProperty(p.video,'error',{value:{code:2},configurable:true});
    r.later(200);await p.tick();
    assert.deepEqual(reloads,[]);
    p.el('connect').click();await settle();
    assert.equal(connected(p),95);
    p.dom.window.close();
  }
  // While the restore waits behind a timeline of another length, that timeline's time is not the video's.
  {
    const r=restoring(),{p}=r;await settle();
    Object.defineProperty(p.video,'duration',{value:20,configurable:true});
    await r.closeAt();
    p.video.currentTime=12;r.later(200);await p.tick();
    p.el('connect').click();await settle();
    assert.equal(connected(p),73);
    assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).pageStart,true);
    p.dom.window.close();
  }
  // Back on that video later from a link, the switch on before its video loads: the link's time.
  {
    const r=restoring(),{p}=r;await settle();
    await r.closeAt();
    p.video.currentTime=95;r.later(200);await p.tick();
    p.w.history.pushState({},'',URL_B);r.later(200);await p.tick();
    p.w.history.pushState({},'',URL_A+'&t=30');
    Object.defineProperty(p.video,'readyState',{value:0,configurable:true});   // not loaded: no time of its own
    r.later(200);await p.tick();
    p.el('connect').click();await settle();
    assert.equal(connected(p),30);
    p.dom.window.close();
  }
  // Moved to another video, the switch on at once: nothing of the previous video's restore.
  for(const waits of [true,false]) {
    const r=restoring(),{p}=r;await settle();
    if(waits) Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
    await r.closeAt();
    p.w.history.pushState({},'',URL_B);p.video.currentTime=0;
    p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,paused:false,speed:1});
    p.el('connect').click();await settle();
    assert.equal(connected(p),0,String(waits));
    p.dom.window.close();
  }
});

test('an ad or another video after the restore ends the watch: nothing reloads',async()=>{
  for(const [name,away] of [['ad',p=>p.w.document.querySelector('#movie_player').classList.add('ad-showing')],
                            ['another video',p=>p.w.history.pushState({},'',URL_B)]]) {
    const r=restoring(),{p,reloads}=r;await settle();
    await r.closeAt();
    assert.equal(p.video.currentTime,73,name);
    away(p);r.later(200);await p.tick();
    p.w.document.querySelector('#movie_player').classList.remove('ad-showing');
    // The page's video stays at the restored time, then fails.
    r.later(10000);await p.tick();
    Object.defineProperty(p.video,'error',{value:{code:2},configurable:true});
    r.later(200);await p.tick();
    assert.deepEqual(reloads,[],name);
    p.dom.window.close();
  }
});

test('a live stream goes on where the page held it: no restore, no reload; paused, it stays paused',async()=>{
  for(const paused of [false,true]) {
    const r=restoring(73,paused),{p,reloads}=r;await settle();
    Object.defineProperty(p.video,'duration',{value:Infinity,configurable:true});
    await r.closeAt();
    assert.equal(p.video.currentTime,42);           // not moved to the player's time
    assert.equal(p.playing(),!paused);
    r.later(30000);await p.tick();await p.tick();
    assert.deepEqual(reloads,[]);
    p.dom.window.close();
  }
});

test('switching back says how the restore ended: playing once the video plays, paused as the player was, or press play',async()=>{
  for(const [live,where] of [[false,' where the desktop player was'],[true,'']])
    for(const [name,paused,refused,end] of [['plays',false,false,'.'],['paused',true,false,', paused.'],
                                            ['refused',false,true,'. Press play in the page to go on.']]) {
      const p=page();await settle();
      if(live) Object.defineProperty(p.video,'duration',{value:Infinity,configurable:true});
      p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused,speed:1});
      p.el('connect').click();await settle();
      // The browser's play settles later: it plays, or it refuses and the video stays paused.
      const play=p.video.play;let settlePlay=null;
      p.video.play=()=>{play();return new Promise((resolve,reject)=>{
        settlePlay=refused ? ()=>{p.video.pause();reject(new Error('refused'));} : resolve;});};
      p.el('back').click();await settle();
      if(paused) assert.equal(settlePlay,null,name);
      else {
        assert.equal(p.el('note').textContent,'Restoring browser playback…',`${name}, live ${live}: before the play settles`);
        settlePlay();await settle();
      }
      assert.equal(p.el('note').textContent,`Browser playback restored${where}${end}`,`${name}, live ${live}`);
      assert.equal(p.playing(),name==='plays',name);
      p.dom.window.close();
    }
});

test('a return that something else ended leaves the note to it, however its play settles',async()=>{
  const playing={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1};
  for(const [name,ad,end,note] of [
    ['the switch on again',false,async r=>{r.p.el('connect').click();await settle();},'Connected to the desktop player.'],
    ['the switch on again during an ad',true,async r=>{r.p.el('connect').click();await settle();},
      'Connected to the desktop player.'],
    ['another tab',false,async r=>{r.p.deliver({type:'released'});await settle();},'Playback moved to another tab.'],
    ['the reload',false,async r=>{r.later(10000);await r.p.tick();await settle();},
      "The page's video did not play. Reloading the page at 1:13…"],
    // YouTube's navigation starts before the address changes; the play settles before a tick sees the next video.
    ['the next video',false,async r=>{r.p.w.document.dispatchEvent(new r.p.w.Event('yt-navigate-start'));
      r.p.w.history.pushState({},'',URL_B);},null],
    ['the page hidden',false,async r=>{r.p.w.dispatchEvent(new r.p.w.Event('pagehide'));},null]])
    for(const refused of [false,true]) {
      const r=restoring(),{p}=r;await settle();
      p.setResponse(playing);p.el('connect').click();await settle();
      if(ad) p.w.document.querySelector('#movie_player').classList.add('ad-showing');
      const play=p.video.play;let settlePlay=null;
      p.video.play=()=>{play();return new Promise((resolve,reject)=>{settlePlay=refused ? reject : resolve;});};
      p.el('back').click();await settle();
      assert.equal(p.el('note').textContent,'Restoring browser playback…',name);
      await end(r);
      settlePlay(new Error('settled after the end'));await settle();
      if(note) assert.equal(p.el('note').textContent,note,`${name}, refused ${refused}`);
      assert.doesNotMatch(p.el('note').textContent,/restored|Press play/,`${name}, refused ${refused}`);
      p.dom.window.close();
    }
});

test('why a session ended stays the note through the return, with the press a refused play needs',async()=>{
  const playing={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1};
  const error='yt-dlp is not installed, so this video cannot play here.';
  const refused='This browser video is no longer playing in the desktop player.';
  // The player's own report that it could not go on is an error (its word, Show log, Close); the others are plain.
  for(const [reason,end,failed] of [
    [error,p=>{p.setResponse({...playing,loaded:false,error,cannotPlay:true});return p.tick();},true],
    ['The desktop player is closed.',p=>{p.setResponse({ok:false,error:'The desktop player is closed.'});return p.tick();},false],
    ['Extension reloaded. Refresh this YouTube tab.',p=>{p.setHook(()=>{throw new Error('Extension context invalidated.');});return p.tick();},false],
    [refused,p=>{p.setHook(msg=>msg.type==='disconnect' ? {ok:false,error:refused} : {...playing});p.el('back').click();},false]])
    for(const wait of [false,true]) for(const blocked of [false,true]) {
      const name=`${reason}, wait ${wait}, play refused ${blocked}`;
      const said=()=>p.el('note').querySelector('.luxacris-note-text')?.textContent ?? p.el('note').textContent;
      const word=failed ? 'Error: ' : '';
      const p=page();await settle();
      p.setResponse(playing);p.el('connect').click();await settle();
      const play=p.video.play;let settlePlay=null;
      p.video.play=()=>{play();return new Promise((resolve,reject)=>{
        settlePlay=blocked ? ()=>{p.video.pause();reject(new Error('refused'));} : resolve;});};
      if(wait) Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
      await end(p);await settle();
      assert.equal(said(),word+reason,name);
      assert.equal(p.el('note').querySelectorAll('.luxacris-note-action').length,failed ? 2 : 0,name);
      if(wait) {Object.defineProperty(p.video,'readyState',{value:1,configurable:true});await p.tick();await settle();}
      settlePlay();await settle();
      assert.equal(said(),blocked ? `${word}${reason} Press play in the page to go on.` : word+reason,name);
      assert.equal(p.el('note').dataset.kind,failed ? 'error' : undefined,name);
      assert.equal(p.video.currentTime,73,name);assert.equal(p.playing(),!blocked,name);
      p.dom.window.close();
    }
});

// The page's note with a timer that runs when a test says 5 s went by (one cleared before then never runs).
function pageWithNoteTimer(t) {
  const p=page();t.after(()=>p.w.close());
  const later=new Map(),timeout=p.w.setTimeout.bind(p.w),clear=p.w.clearTimeout.bind(p.w);
  let last=1e6;
  p.w.setTimeout=(fn,ms)=>ms===5000 ? (later.set(++last,fn),last) : timeout(fn,ms);
  p.w.clearTimeout=id=>later.has(id) ? later.delete(id) : clear(id);
  const note=()=>p.el('note');      // mounted once the page has settled
  const fiveSeconds=()=>{const due=[...later.values()];later.clear();due.forEach(fn=>fn());};
  return {...p,note,fiveSeconds,
    said:()=>note().querySelector('.luxacris-note-text')?.textContent ?? note().textContent,
    actions:()=>[...note().querySelectorAll('.luxacris-note-action')]};
}
const PLAYING={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1};
// The player's own report that it cannot play the video, as its status says it.
const FAILING=reason=>({...PLAYING,error:reason,cannotPlay:true});

// The page's notice of New versions (content.js, notice; player-controls.js, showNotice): the note's notice form, its
// words and Download and Close, where nothing plays in the page (before the load, paused, ended), until its Close or
// until the status no longer has it; a message takes the note for its time; no version number or address in YouTube's
// document. This extension older than the player first, then the new version.
const NOTICE={tag:'v1.0.2',page:'https://github.com/luxacris/luxacris/releases/tag/v1.0.2',text:'A new version is out.',
  tip:'Open the release page in your browser'};
const OLDER='This extension is older than the desktop player: click Reload on its card in the browser\'s extensions page, then refresh YouTube.';
// The page's status, a second later each time (the page asks once a second).
function statuses(p) {
  let now=Date.now();p.w.Date.now=()=>now;
  return async response=>{p.setResponse(response);now+=1500;await p.tick();await settle();};
}
test('the page\'s notice shows where nothing plays, with Download and Close, until its Close or the status drops it',async t=>{
  const p=pageWithNoteTimer(t);await settle();
  const status=statuses(p);
  const opened=[];p.w.open=(...args)=>{opened.push(args);return null;};
  const shown=()=>p.note().hidden ? null : [p.note().dataset.kind,p.said(),p.actions().map(a=>[a.textContent,a.title])];
  const actions=[['Download','Open the release page in your browser'],['Close','Close this message']];
  p.setResponse({...PLAYING,loaded:false,loading:true,release:NOTICE});p.el('connect').click();await settle();
  assert.equal(p.said(),'Opening video in the desktop player…','a message holds the note for its time');
  await status({...PLAYING,loaded:false,loading:true,release:NOTICE});
  assert.equal(p.said(),'Opening video in the desktop player…');
  p.fiveSeconds();
  assert.deepEqual(shown(),['notice','A new version is out.',actions],'before the load');
  await status({...PLAYING,release:NOTICE});
  assert.equal(shown(),null,'never over a playing video');
  await status({...PLAYING,paused:true,release:NOTICE});
  assert.deepEqual(shown(),['notice','A new version is out.',actions],'paused');
  const close=p.actions()[1];close.focus();
  await status({...PLAYING,paused:true,release:NOTICE});
  assert.equal(p.w.document.activeElement,close,'the focus stays on its button');
  await status({...PLAYING,paused:true,release:NOTICE,notice:{id:7,text:'The video renderer restarted.'}});
  assert.equal(p.said(),'The video renderer restarted.','a message takes the note');
  p.fiveSeconds();
  assert.deepEqual(shown(),['notice','A new version is out.',actions],'and gives it back');
  await status({...PLAYING,end:'early',release:NOTICE});
  assert.equal(shown()?.[1],'A new version is out.','ended');
  await status({...PLAYING,paused:true,release:NOTICE});
  p.fiveSeconds();await status({...PLAYING,paused:true,release:NOTICE});
  assert.equal(shown()?.[1],'A new version is out.','no five-second life');
  assert.equal(p.w.document.documentElement.outerHTML.includes('1.0.2'),false,'no version or address in the document');
  p.actions()[0].click();
  assert.deepEqual(opened,[[NOTICE.page,'_blank','noopener,noreferrer']]);
  p.setHook(m=>m.type==='dismiss' ? {ok:false} : {...PLAYING,paused:true,release:NOTICE});
  p.actions()[1].click();await settle();
  assert.equal(shown()?.[1],'A new version is out.','a Close the player\'s record did not keep: it stays');
  p.setHook(null);
  p.actions()[1].click();await settle();
  assert.equal(shown(),null);
  assert.deepEqual(p.calls.filter(m=>m.type==='dismiss').map(m=>({...m})),[{type:'dismiss',value:'v1.0.2'},{type:'dismiss',value:'v1.0.2'}]);
  await status({...PLAYING,paused:true,release:NOTICE});
  assert.equal(shown(),null,'closed, while the status still has it');
  await status({...PLAYING,paused:true,release:{...NOTICE,tag:'v1.0.3'}});
  assert.equal(shown()?.[1],'A new version is out.','a newer release');
  for(const release of [null,undefined]) {
    await status({...PLAYING,paused:true,...(release===null ? {release} : {})});
    assert.equal(shown(),null,'no longer due: an Off, a Close in a player, an install');
  }
});

test('the page\'s notices: the older extension first, its Close kept, a message or an error over them',async t=>{
  const p=pageWithNoteTimer(t);await settle();
  const status=statuses(p);
  const tip='In the page works in Edge, Chrome and Firefox: the desktop player cannot follow this browser\'s window, so videos play in a detached window.';
  const opening={...PLAYING,loaded:false,loading:true,inPageOff:{value:'Not in this browser',tip},release:NOTICE};
  p.setResponse({...opening,older:OLDER});p.el('connect').click();await settle();
  await status(opening);
  assert.equal(p.said(),tip,'why the video plays apart, while it opens');
  p.fiveSeconds();
  assert.equal(p.said(),OLDER);assert.deepEqual(p.actions().map(a=>a.textContent),['Close']);
  p.actions()[0].click();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='olderClosed').map(m=>m.type),['olderClosed']);
  assert.equal(p.said(),'A new version is out.','then the new version');
  await status({...PLAYING,error:'This video is unavailable.',cannotPlay:true,release:NOTICE});
  assert.equal(p.note().dataset.kind,'error');assert.equal(p.said(),'Error: This video is unavailable.');
});

test('why the desktop player could not go on with the video stays the note, an error with Show log and Close',async t=>{
  const p=pageWithNoteTimer(t);await settle();
  const reason='This video is unavailable.';
  p.setResponse(PLAYING);p.el('connect').click();await settle();
  assert.equal(p.said(),'Connected to the desktop player.');
  p.fiveSeconds();assert.equal(p.note().hidden,true,'a plain note goes after 5 s');
  p.setResponse(FAILING(reason));await p.tick();await settle();
  assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
  assert.equal(p.note().hidden,false);assert.equal(p.note().dataset.kind,'error');
  assert.notEqual(p.w.getComputedStyle(p.note()).display,'none','the error form is drawn');
  assert.equal(p.said(),`Error: ${reason}`,'the return keeps the reason');
  assert.match(p.note().querySelector('.luxacris-note-mark').style.getPropertyValue('--luxacris-glyph'),/icons\/alert-octagon\.png/);
  const [log,close]=p.actions();
  assert.deepEqual([log.textContent,log.title,close.textContent,close.title],
    ['Show log','Open the Playback log','Close','Close this message']);
  p.fiveSeconds();await settle();
  assert.equal(p.note().hidden,false,'an error stays past 5 s');assert.equal(p.said(),`Error: ${reason}`);
  // Show log asks the player for its Playback log, naming nothing of the video; a page script's click does nothing.
  p.setHook(msg=>msg.type==='log' ? {ok:true} : {...PLAYING});
  const start=p.calls.length;
  log.dispatchEvent(p.fromPage(new p.w.MouseEvent('click',{bubbles:true})));await settle();
  assert.deepEqual(p.calls.slice(start),[]);
  log.click();await settle();
  assert.deepEqual(p.calls.slice(start).map(m=>JSON.stringify(m)),['{"type":"log"}']);
  assert.equal(p.note().hidden,false);assert.equal(p.said(),`Error: ${reason}`);
  // A player that cannot show it says why, in the note's place.
  const closed='The desktop player is closed. Turn on the switch to start it again.';
  p.setHook(msg=>msg.type==='log' ? {ok:false,error:closed} : {...PLAYING});
  log.click();await settle();
  assert.equal(p.said(),closed);assert.equal(p.note().dataset.kind,undefined);assert.deepEqual(p.actions(),[]);
});

test('the error is said so away from the video\'s page and on a page back from the browser\'s cache',async t=>{
  const reason='The video renderer stopped.';
  await t.test('on YouTube\'s home page',async t=>{
    const p=pageWithNoteTimer(t);await settle();
    p.setResponse(PLAYING);p.el('connect').click();await settle();
    p.w.history.pushState({},'','https://www.youtube.com/');
    p.setResponse(FAILING(reason));await p.tick();await settle();
    assert.equal(p.said(),`Error: ${reason}`);assert.equal(p.actions().length,2);
  });
  await t.test('back from the cache',async t=>{
    const p=pageWithNoteTimer(t);await settle();
    p.setResponse(PLAYING);p.el('connect').click();await settle();
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide',{persisted:true}));
    p.setSessionActive(true);p.setResponse(FAILING(reason));
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow',{persisted:true}));await settle();
    assert.equal(p.said(),`Error: ${reason}`);assert.equal(p.actions().length,2);
  });
});

test('an older player, which does not say it cannot play the video, has its error said as a plain note',async t=>{
  const p=pageWithNoteTimer(t);await settle();
  p.setResponse(PLAYING);p.el('connect').click();await settle();
  p.setResponse({...PLAYING,error:'This video is unavailable.'});await p.tick();await settle();
  assert.equal(p.said(),'This video is unavailable.');assert.deepEqual(p.actions(),[]);
  p.fiveSeconds();assert.equal(p.note().hidden,true);
});

test('the error stays closed while the page still takes the video back, and a reply asked for the last video writes no note',async t=>{
  const reason='This video is unavailable.';
  await t.test('closed during the return',async t=>{
    const p=pageWithNoteTimer(t);await settle();
    p.setResponse(PLAYING);p.el('connect').click();await settle();
    Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
    p.setResponse(FAILING(reason));await p.tick();await settle();
    assert.equal(p.said(),`Error: ${reason}`);
    p.actions()[1].click();await settle();
    Object.defineProperty(p.video,'readyState',{value:1,configurable:true});
    await p.tick();await settle();
    assert.equal(p.video.currentTime,73,'the return goes on');assert.equal(p.note().hidden,true);
  });
  await t.test('a status asked for the last video',async t=>{
    const p=pageWithNoteTimer(t);await settle();
    p.setResponse(PLAYING);p.el('connect').click();await settle();p.fiveSeconds();
    let answer;p.setHook(msg=>msg.type==='status' ? new Promise(resolve=>answer=resolve) : {...PLAYING});
    const polled=p.tick();await settle();
    assert.equal(typeof answer,'function');
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',URL_B);
    answer(FAILING(reason));await polled;await settle();
    assert.equal(p.note().hidden,true);
  });
  await t.test('Show log asked for the last video',async t=>{
    const p=pageWithNoteTimer(t);await settle();
    p.setResponse(PLAYING);p.el('connect').click();await settle();
    p.setResponse(FAILING(reason));await p.tick();await settle();
    let answer;p.setHook(msg=>msg.type==='log' ? new Promise(resolve=>answer=resolve) : {...PLAYING});
    p.actions()[0].click();await settle();
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',URL_B);
    assert.equal(p.note().hidden,true);
    answer({ok:false,error:'The desktop player is closed.'});await settle();
    assert.equal(p.note().hidden,true);
  });
});

test('an open the player refuses because it cannot play the video is said as an error, with Show log',async t=>{
  const stopped='The video renderer is stopped: mpv stopped again soon after a restart. It starts again for a video played in 2 min.';
  // Another refusal (no cannotPlay) stays a plain note.
  for(const [cannotPlay,word,actions] of [[true,'Error: ',2],[false,'',0]]) {
    const p=pageWithNoteTimer(t);await settle();
    p.setHook(msg=>msg.type==='connect' ? {ok:false,error:stopped,...(cannotPlay ? {cannotPlay} : {})} : {ok:true});
    p.el('connect').click();await settle();
    assert.equal(p.said(),word+stopped);assert.equal(p.actions().length,actions);
    p.fiveSeconds();assert.equal(p.note().hidden,!cannotPlay);
  }
});

test('a note other than the error keeps its time when YouTube opens another video',async t=>{
  const p=pageWithNoteTimer(t);await settle();
  const warning='Your settings are not being saved: Windows could not save them (Access is denied). Changes you make are not kept.';
  p.setResponse(PLAYING);p.el('connect').click();await settle();p.fiveSeconds();
  p.setResponse({...PLAYING,settingsWarning:warning});await p.tick();await settle();
  assert.equal(p.said(),warning);
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  assert.equal(p.note().hidden,false);assert.equal(p.said(),warning);
  p.fiveSeconds();assert.equal(p.note().hidden,true);
});

test("the error note goes when it is closed, when another message takes its place and when YouTube opens another video",async t=>{
  const reason='The video renderer stopped.';
  const failed=async p=>{
    p.setResponse(PLAYING);p.el('connect').click();await settle();
    p.setResponse(FAILING(reason));await p.tick();await settle();
    assert.equal(p.said(),`Error: ${reason}`);assert.equal(p.note().hidden,false);
  };
  await t.test('closed',async t=>{
    const p=pageWithNoteTimer(t);await settle();await failed(p);
    const start=p.calls.length;
    p.actions()[1].click();await settle();
    assert.equal(p.note().hidden,true);assert.deepEqual(p.calls.slice(start),[]);
  });
  await t.test('the switch on again',async t=>{
    const p=pageWithNoteTimer(t);await settle();await failed(p);
    let answer;p.setHook(msg=>msg.type==='connect' ? new Promise(resolve=>answer=resolve) : {...PLAYING});
    p.el('connect').click();await settle();
    assert.equal(p.said(),'Connecting to the desktop player…');assert.deepEqual(p.actions(),[]);
    answer({...PLAYING});await settle();
  });
  await t.test('another video',async t=>{
    const p=pageWithNoteTimer(t);await settle();await failed(p);
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    assert.equal(p.note().hidden,true);
  });
});

test("a switch-on sends the return's time while it waits for the video, the page's own once it is applied",async()=>{
  for(const live of [false,true]) for(const phase of ['waiting','applied','played']) {
    const p=page();await settle();
    if(live) Object.defineProperty(p.video,'duration',{value:Infinity,configurable:true});
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:2});
    p.el('connect').click();await settle();
    const play=p.video.play;let started=null;
    p.video.play=()=>{play();return new Promise(resolve=>{started=resolve;});};
    if(phase==='waiting') Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
    p.el('back').click();await settle();
    if(phase==='played') {started();await settle();}
    p.video.currentTime=20;p.video.playbackRate=1.25;p.video.pause();     // the viewer's seek, speed and pause
    p.el('connect').click();await settle();
    const sent=p.calls.filter(m=>m.type==='connect').at(-1);
    assert.deepEqual([sent.position,sent.speed,sent.paused],phase==='waiting' ? [73,2,false] : [20,1.25,true],
      `live ${live}, ${phase}`);
    p.dom.window.close();
  }
});

test("a second return before the first one's play settles: the first settles into nothing, the second says how",async()=>{
  for(const first of ['reject','resolve']) {
    const p=page();await settle();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1});
    p.el('connect').click();await settle();
    const play=p.video.play,plays=[];
    p.video.play=()=>{play();return new Promise((resolve,reject)=>plays.push({resolve,reject}));};
    p.el('back').click();await settle();
    p.el('connect').click();await settle();
    p.el('back').click();await settle();
    assert.equal(plays.length,2,first);
    plays[0][first](new Error('interrupted by a pause'));await settle();
    assert.equal(p.el('note').textContent,'Restoring browser playback…',first);
    plays[1].resolve();await settle();
    assert.equal(p.el('note').textContent,'Browser playback restored where the desktop player was.',first);
    p.dom.window.close();
  }
});

test('with nothing of the page to return, the note says why the session ended, or that it is disconnected',async()=>{
  const tab='Another tab is playing in the desktop player. Turn on the switch to play this video there.';
  for(const [note,playing,end] of [
    // The switch off where the desktop player had another video: the page's video goes on as it was.
    ['Disconnected from the desktop player.',true,p=>{
      p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:12,duration:100,paused:false,speed:1});
      p.el('back').click();}],
    // Another tab has the desktop player: the page's video stays held.
    [tab,false,p=>{p.setResponse({ok:false,released:true,error:tab});return p.tick();}],
    // The desktop player's window opened something of its own: the same.
    [OPENED_HERE.error,false,p=>{p.setResponse(OPENED_HERE);return p.tick();}]]) {
    const p=page();await settle();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1});
    p.el('connect').click();await settle();
    await end(p);await settle();
    assert.equal(p.el('note').textContent,note);
    assert.equal(p.video.currentTime,42,note);assert.equal(p.playing(),playing,note);
    p.dom.window.close();
  }
});

test('an ad the browser will not play asks for a press, after the reason, while the restore still waits',async()=>{
  const press='Press play in the page to return to your saved position.',closed='The desktop player is closed.';
  for(const [reason,end] of [['',p=>p.el('back').click()],[closed,p=>{p.setResponse({ok:false,error:closed});return p.tick();}]])
    for(const late of [false,true]) {
      const p=page();await settle();
      p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:1});
      p.el('connect').click();await settle();
      const player=p.w.document.querySelector('#movie_player');player.classList.add('ad-showing');
      let refuse=null;
      p.video.play=()=>new Promise((resolve,reject)=>{refuse=refuse || reject;});     // the ad's play first
      await end(p);await settle();
      // Late: the ad is over and the restore applied before the ad's refusal arrives.
      if(late) {player.classList.remove('ad-showing');await p.tick();await settle();}
      refuse(new Error('refused'));await settle();
      assert.equal(p.el('note').textContent,
        late ? reason || 'Restoring browser playback…' : reason ? `${reason} ${press}` : press,`${reason}, late ${late}`);
      p.dom.window.close();
    }
});

test('a paused video whose page reloads stays paused there, once, unless the user plays it',async()=>{
  const r=restoring(73,true),{p,reloads}=r;await settle();
  Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
  await r.closeAt();
  r.later(10000);await p.tick();
  assert.equal(reloads.length,1);
  assert.equal(p.w.sessionStorage.getItem('luxacris-paused'),'aqz-KE-bpKQ');
  p.dom.window.close();
  // started: the page plays its video before this script runs (it runs once the page is idle).
  for(const [name,user,ad,paused,started] of [['autoplay',false,false,true,false],
                                              ['the user plays',true,false,false,false],
                                              ['after an ad',false,true,true,false],
                                              ['playing once the page is idle',false,false,true,true],
                                              ['playing an ad once the page is idle',false,true,true,true],
                                              ['playing once the page is idle, the user acted',true,false,false,true]]) {
    const q=page(URL_A+'&t=73s',{before:w=>{
      w.sessionStorage.setItem('luxacris-paused','aqz-KE-bpKQ');
      if(user) Object.defineProperty(w.navigator,'userActivation',{value:{hasBeenActive:true}});
      if(!started) w.document.querySelector('video').pause();
      if(started && ad) w.document.querySelector('#movie_player').classList.add('ad-showing');
    }});
    await settle();
    assert.equal(q.w.sessionStorage.getItem('luxacris-paused'),null,name);   // read once
    const player=q.w.document.querySelector('#movie_player');
    const play=()=>{q.video.play();q.video.dispatchEvent(new q.w.Event('play'));};
    if(started && !ad) {
      assert.equal(q.playing(),!paused,name);
    } else {
      const preview=q.w.document.createElement('video');preview.pause=()=>{};
      q.w.document.body.append(preview);preview.dispatchEvent(new q.w.Event('play'));   // another video's play
      if(ad) {
        player.classList.add('ad-showing');play();
        assert.equal(q.playing(),true,name);
        player.classList.remove('ad-showing');
      }
      play();
      assert.equal(q.playing(),!paused,name);
    }
    play();
    assert.equal(q.playing(),true,name);           // once
    q.dom.window.close();
  }
  // Another video's page is not held.
  const q=page(URL_B,{before:w=>w.sessionStorage.setItem('luxacris-paused','aqz-KE-bpKQ')});await settle();
  assert.equal(q.playing(),true);                 // playing once the page is idle: not held either
  q.video.play();q.video.dispatchEvent(new q.w.Event('play'));
  assert.equal(q.playing(),true);
  q.dom.window.close();
});

test('the page reload replaces the address: Back does not return to the page that failed',()=>{
  const calls=[];
  const context=vm.createContext({location:{replace:url=>calls.push(['replace',url]),assign:url=>calls.push(['assign',url])}});
  vm.runInContext(read('shared.js'),context);
  context.LuxAcris.reload('https://www.youtube.com/watch?v=aqz-KE-bpKQ&t=73s');
  assert.deepEqual(calls,[['replace','https://www.youtube.com/watch?v=aqz-KE-bpKQ&t=73s']]);
});

test('Space and Enter turn the switch where only the keys the user presses are trusted, once for a held key',async()=>{
  const p=page();await settle();
  const user=new WeakSet();
  p.w.LuxAcris.trusted=event=>user.has(event);    // as a browser: a script's element.click() is no user's
  const toggle=p.el('connect');toggle.focus();
  const send=(type,name,options={})=>{
    const event=new p.w.KeyboardEvent(type,{key:name,bubbles:true,cancelable:true,...options});
    user.add(event);toggle.dispatchEvent(event);return event;
  };
  toggle.click();await settle();
  assert.equal(toggle.getAttribute('aria-checked'),'false');          // a page script's click does nothing
  let on=false;
  for(const name of [' ','Enter',' ','Enter']) {
    assert.equal(send('keydown',name).defaultPrevented,true,name);
    await settle();
    for(let i=0;i<3;i++) {send('keydown',name,{repeat:true});await settle();}
    send('keyup',name);await settle();
    on=!on;
    assert.equal(toggle.getAttribute('aria-checked'),String(on),name);
  }
  assert.equal(p.calls.filter(m=>m.type==='connect').length,2);
  assert.equal(p.calls.filter(m=>m.type==='disconnect').length,2);
  p.dom.window.close();
});

test('the switch takes the time playback came back at while the page video has not loaded',async()=>{
  const r=restoring(),{p,reloads}=r;await settle();
  Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
  p.video.currentTime=0;
  await r.closeAt();
  r.later(3000);await p.tick();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused:false,speed:2});
  p.el('connect').click();await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).position,73);
  r.later(20000);await p.tick();
  assert.deepEqual(reloads,[]);                    // the switch ends the wait
  p.dom.window.close();
});

test('during an ad before the page video comes back, the switch takes the time, speed and play state playback came back with',async()=>{
  for(const paused of [false,true]) {
    const r=restoring(73,paused),{p}=r;await settle();
    Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
    await r.closeAt();
    p.video.playbackRate=1;                         // the page's own rate, not the player's 2x
    p.w.document.querySelector('#movie_player').classList.add('ad-showing');
    r.later(3000);await p.tick();
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:73,duration:100,paused,speed:2});
    p.el('connect').click();await settle();
    const sent=p.calls.filter(m=>m.type==='connect').at(-1);
    assert.equal(sent.position,73);
    assert.equal(sent.paused,paused);
    assert.equal(sent.speed,2);
    p.dom.window.close();
  }
});

test("the time playback came back at is that video's only: another video starts at its own",async()=>{
  const r=restoring(),{p,reloads}=r;await settle();
  Object.defineProperty(p.video,'readyState',{value:0,configurable:true});
  p.video.currentTime=0;
  await r.closeAt();
  p.w.history.pushState({},'',URL_B);
  r.later(200);await p.tick();
  p.setResponse({ok:true,loaded:true,video:'Ab3_dE5-gH7',position:0,duration:100,paused:false,speed:1});
  p.el('connect').click();await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).position,0);
  r.later(20000);await p.tick();
  assert.deepEqual(reloads,[]);                    // the other video's wait ended with the page's video
  p.dom.window.close();
});

test('late poll failure cannot undo a completed return to browser',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  let reply;
  p.setHook(msg=>msg.type==='status'?new Promise(resolve=>reply=resolve):
    {ok:true,loaded:true,video:'aqz-KE-bpKQ',position:84,duration:100,paused:true,speed:2});
  const polling=p.tick();await settle();
  p.el('back').click();await settle();
  reply({ok:false,error:'old connection error'});await polling;
  assert.equal(p.video.currentTime,84);
  assert.equal(p.playing(),false);
  assert.match(p.el('note').textContent,/Browser playback restored/);
  p.dom.window.close();
});

test('rapid playback toggles use the latest intent and ignore older poll snapshots',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  let reply;
  p.setHook(msg=>msg.type==='status'?new Promise(resolve=>reply=resolve):{ok:true});
  const polling=p.tick();await settle();
  const play=p.w.document.querySelector('.ytp-play-button');
  play.click();play.click();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='pause').map(m=>m.value),[true,false]);
  reply({ok:true,loaded:true,video:'aqz-KE-bpKQ',paused:true});await polling;
  assert.equal(play.getAttribute('aria-label'),'Pause (k)');
  p.dom.window.close();
});

test('a busy status at a restored page keeps the session: the page asks again a second later',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide',{persisted:true}));
  let late=true;
  p.setHook(msg=>msg.type==='session' ? {ok:true,active:true} : msg.type==='status' && late ? (late=false,{...BUSY})
    : {ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1.5});
  p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow',{persisted:true}));await settle();
  assert.equal(p.calls.filter(m=>m.type==='status').length,1);
  assert.notEqual(p.el('note').textContent,BUSY.error);
  await new Promise(resolve=>setTimeout(resolve,1100));await settle();
  assert.equal(p.calls.filter(m=>m.type==='status').length,2);
  assert.equal(p.el('connect').getAttribute('aria-checked'),'true');
  p.dom.window.close();
});

test('back-forward cache restoration resumes session polling and follows navigation',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide',{persisted:true}));
  assert.equal(p.video.muted,false);
  assert.equal(p.w.document.querySelector('#movie_player').classList.contains('luxacris-native-active'),false);
  p.setSessionActive(true);
  p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow',{persisted:true}));await settle();
  assert.equal(p.el('connect').getAttribute('aria-checked'),'true');
  // Its first status names what the tab holds (no page shown): the player answers in this extension's form.
  assert.equal(p.calls.findLast(m=>m.type==='status').page,null);
  assert.equal(p.video.muted,false);
  await p.tick();assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
  p.w.history.pushState({},'',URL_B);await p.tick();
  assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).url,URL_B);
  p.dom.window.close();
});

test('comparison preserves selections; detached fullscreen keys target native player only',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,mode:'detached',loaded:true,video:'aqz-KE-bpKQ',compare:false,fullscreen:false,pictureSummary:'Deband · Upscale · Sharpen',
    picture:{deband:true,debander:'Deband · compressed video',sharpen:true},
    menu:{...MODEL,post:{...MODEL.post,rows:MODEL.post.rows.map(r=>r.kind==='compare' ? {...r,checked:true} : r)}}});
  p.el('connect').click();await settle();
  const key=k=>p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true}));
  key('b');await settle();
  p.w.document.querySelector('.ytp-settings-button').click();
  const clickText=text=>[...p.w.document.querySelectorAll('.luxacris-menu button')].find(b=>b.textContent.includes(text)).click();
  assert.match(p.w.document.querySelector('.luxacris-menu').textContent,/Original · comparison/);
  clickText('Post-processing');await settle();
  assert.match(p.w.document.querySelector('.luxacris-menu').textContent,/Sharpening/);
  const compareRow=[...p.w.document.querySelectorAll('.luxacris-menu [role=menuitemcheckbox]')].find(b=>b.textContent.includes('Compare original'));
  assert.equal(compareRow.getAttribute('aria-checked'),'true');
  clickText('Compare original');await settle();key('Escape');
  key('f');await settle();key('Escape');await settle();
  p.video.dispatchEvent(new p.w.MouseEvent('dblclick',{bubbles:true,cancelable:true}));await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='compare').map(m=>m.value),[true,false]);
  assert.deepEqual(p.calls.filter(m=>m.type==='fullscreen').map(m=>m.value),[true,false,true]);
  assert.equal(p.calls.filter(m=>m.type==='picture').length,0);
  p.dom.window.close();
});

test('releasing the tab invalidates a delayed connection reply',async()=>{
  const p=page();await settle();let reply;
  p.setHook(()=>new Promise(resolve=>reply=resolve));
  p.el('connect').click();await settle();
  p.deliver({type:'released'});
  reply({ok:true,loaded:true,video:'aqz-KE-bpKQ'});await settle();
  assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
  assert.equal(p.video.muted,false);
  p.dom.window.close();
});

test('return waits for a replaced video element to load, and navigation cancels that restore',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  const replacement=p.w.document.createElement('video');replacement.className='html5-main-video';
  let paused=false;replacement.pause=()=>{paused=true;};replacement.play=async()=>{paused=false;};
  p.video.replaceWith(replacement);
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:83,duration:100,paused:true,speed:1.75});
  p.el('back').click();await settle();
  assert.equal(replacement.currentTime,0);
  Object.defineProperty(replacement,'readyState',{value:1,configurable:true});
  Object.defineProperty(replacement,'duration',{value:100,configurable:true});
  await p.tick();
  assert.equal(replacement.currentTime,83);
  assert.equal(replacement.playbackRate,1.75);
  assert.equal(paused,true);
  p.el('connect').click();await settle();
  p.w.document.querySelector('#movie_player').classList.add('ad-showing');
  p.el('back').click();await settle();
  p.w.history.pushState({},'',URL_B);
  replacement.currentTime=0;
  p.w.document.querySelector('#movie_player').classList.remove('ad-showing');
  await p.tick();assert.equal(replacement.currentTime,0);
  p.dom.window.close();
});

// The host's reply when the player took a request and did not answer in time (native_host.BUSY).
const BUSY={ok:false,busy:true,error:'The desktop player is busy and did not respond. Try again in a moment.'};

test('a busy native status keeps the tab\'s session and its connection, and a closed player still ends it',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  const disconnects=b.disconnects();
  b.setResponse(BUSY);
  assert.equal((await b.send({type:'status'})).busy,true);
  assert.equal((await b.send({type:'session'})).active,true);
  assert.equal(b.disconnects(),disconnects);
  b.setResponse({ok:false,error:'The desktop player is closed.'});
  await b.send({type:'status'});
  assert.equal((await b.send({type:'session'})).active,false);
});

test('a late answer to an open is read from the player\'s status: an open it took is the tab\'s; another hand-over, of the same video too, is refused',async()=>{
  const other='b'.repeat(32), refused={ok:false,error:'This video is unavailable.'};
  // 'own': the hand-over the open named (its playId). Another browser's of the same video has its own; the video shown
  // with no playback id is not a page's open (the player's own window plays it).
  for(const [opened,shown,id,taken,asked] of [[BUSY,'aqz-KE-bpKQ','own',true,['status','open','status']],
      [BUSY,'aqz-KE-bpKQ',other,false,['status','open','status']],[BUSY,'Ab3_dE5-gH7',other,false,['status','open','status']],
      [BUSY,'aqz-KE-bpKQ',undefined,false,['status','open','status']],[refused,'aqz-KE-bpKQ','own',false,['status','open']]]) {
    const b=background(),opening=()=>b.messages.find(m=>m.action==='open');
    b.setResponse(msg=>msg.action==='open' ? opened :
      {ok:true,loaded:false,loading:true,video:shown,playId:id==='own' ? opening()?.playId : id});
    const reply=await b.send({type:'connect',url:URL_A});
    const playId=opening().playId;
    assert.match(playId,/^[0-9a-f]{32}$/);
    assert.equal(reply.ok,taken,shown);assert.equal(reply.error,taken ? undefined : opened.error,shown);
    assert.deepEqual([b.storage.ownerTab,b.storage.ownerVideo,b.storage.playId],taken ? [1,'aqz-KE-bpKQ',playId] : [undefined,undefined,undefined]);
    assert.deepEqual(b.messages.map(m=>m.action),asked);
  }
});

// The player's answer to the page whose hand-over its own window's open ended (browser_bridge.OPENED_HERE).
const OPENED_HERE={ok:false,released:true,error:'Another video was opened in the desktop player. Turn on the switch to play this one there.'};

test('a status for a hand-over the player\'s own open ended ends the tab\'s session, the player left as it is',async()=>{
  const b=background(),playId='b'.repeat(32);
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,speed:1,playId});
  await b.send({type:'connect',url:URL_A});
  assert.equal(b.storage.playId,playId);
  b.setResponse(msg=>msg.action==='status' && msg.watchPlay===playId ? OPENED_HERE : {ok:true});
  const sent=b.messages.length,disconnects=b.disconnects();
  const reply=await b.send({type:'status'});
  assert.deepEqual([reply.ok,reply.released,reply.error],[false,true,OPENED_HERE.error]);
  assert.deepEqual(b.messages.slice(sent).map(m=>[m.action,m.watchPlay]),[['status',playId]]);     // no release
  assert.equal((await b.send({type:'session'})).active,false);
  assert.equal(b.disconnects(),disconnects+1);
});

test('a follow-up hand-over of a playback the player\'s own open ended ends the tab\'s session as its status does',async()=>{
  const b=background(),playId='b'.repeat(32),video='aqz-KE-bpKQ';
  b.setResponse({ok:true,loaded:true,video,position:42,speed:1,playId});
  await b.send({type:'connect',url:URL_A});
  b.setResponse(msg=>msg.action==='open' && msg.follow===playId ? OPENED_HERE : {ok:true,video:'Ab3_dE5-gH7'});
  const disconnects=b.disconnects();
  const reply=await b.send({type:'connect',url:URL_B,fromVideo:video,follow:playId},1,URL_B);
  assert.deepEqual([reply.ok,reply.released,reply.error],[false,true,OPENED_HERE.error]);
  assert.deepEqual([b.storage.ownerTab,b.storage.ownerVideo,b.storage.playId],[undefined,undefined,undefined]);
  assert.equal(b.disconnects(),disconnects+1);
});

test('the page whose follow-up the player answers as ended keeps YouTube\'s next video paused and says why',async()=>{
  const p=page();await settle();
  const playId='a'.repeat(32);
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1.5,playId});
  p.el('connect').click();await settle();
  assert.equal(p.playing(),false);
  // The player's own window opened something; YouTube moves this tab to its next video before its next status.
  p.w.history.pushState({},'',URL_B);
  p.setHook(msg=>msg.type==='connect' ? OPENED_HERE : msg.type==='session' ? {ok:true,active:true} : OPENED_HERE);
  await p.tick();await settle();await settle();
  assert.equal(p.calls.filter(m=>m.type==='connect').at(-1).follow,playId);
  assert.deepEqual([p.playing(),p.el('connect').getAttribute('aria-checked'),p.el('note').textContent],
    [false,'false',OPENED_HERE.error]);
  p.dom.window.close();
});

test('failed native status clears stale session ownership',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  b.setResponse({ok:false,error:'player closed'});
  await b.send({type:'status'});
  assert.equal((await b.send({type:'session'})).active,false);
});

test('Show log reaches the player with no tab owning a session; a connection made for it alone closes again',async()=>{
  const b=background();
  b.setResponse({ok:true});
  assert.equal((await b.send({type:'log'})).ok,true);
  assert.deepEqual(Object.keys(b.messages.at(-1)).filter(k=>k!=='requestId'),['action']);
  assert.equal(b.messages.at(-1).action,'log');assert.equal(b.disconnects(),1);
  // A Show log the player cannot answer closes its connection too.
  const closed=background();closed.setResponse({ok:false,error:'The desktop player is closed.'});
  assert.equal((await closed.send({type:'log'})).ok,false);assert.equal(closed.disconnects(),1);
  // While another tab's video plays in the player, its connection stays.
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,speed:1.5});
  await b.send({type:'connect',url:URL_A},2);
  b.setResponse({ok:true});
  assert.equal((await b.send({type:'log'},1)).ok,true);
  assert.equal(b.messages.at(-1).action,'log');assert.equal(b.disconnects(),1);
});

test('a reported native playback error silences native audio before browser recovery',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  b.setResponse({ok:true,video:'aqz-KE-bpKQ',loaded:true,error:'Renderer error'});
  const result=await b.send({type:'status'});
  assert.equal(result.error,'Renderer error');
  assert.equal(b.messages.at(-1).action,'release');
  assert.equal(b.storage.ownerTab,undefined);
});

test('the background passes on that a key made a change, and nothing else in its place',async()=>{
  const b=background();
  await b.send({type:'connect',url:URL_A});
  for(const byKey of [true,false,'yes',undefined]) await b.send({type:'volume',video:'aqz-KE-bpKQ',value:40,byKey});
  assert.deepEqual(b.messages.filter(m=>m.action==='volume').map(m=>'byKey' in m ? m.byKey : null),[true,null,null,null]);
});

test('the background forwards the page a request names with the revision held; its check and its open name none',async()=>{
  const b=background();
  await b.send({type:'connect',url:URL_A});
  assert.deepEqual(b.messages.filter(m=>['status','open'].includes(m.action)).map(m=>[m.action,m.page]),
    [['status',null],['open',null]]);
  await b.send({type:'status',page:'motion',pageRevision:12,metaRevision:3});
  let sent=b.messages.at(-1);
  assert.deepEqual([sent.action,sent.page,sent.pageRevision,sent.metaRevision],['status','motion',12,3]);
  await b.send({type:'page',video:'aqz-KE-bpKQ',value:'post',page:'post'});
  sent=b.messages.at(-1);
  assert.deepEqual([sent.action,sent.value,sent.page,'pageRevision' in sent],['page','post','post',false]);
  await b.send({type:'picture',video:'aqz-KE-bpKQ',value:{sharpen:true},page:null,pageRevision:-1});
  sent=b.messages.at(-1);
  assert.deepEqual([sent.action,sent.page,'pageRevision' in sent],['picture',null,false],'only whole numbers pass');
  await b.send({type:'status',page:{id:'post'}});
  assert.equal('page' in b.messages.at(-1),false,'a page is a name or null');
});

test('YouTube sign-in is opt-in and uses only the tab own cookie store',async()=>{
  const b=background();
  const cookie=(name,storeId)=>({name,value:'v-'+storeId,domain:'.youtube.com',path:'/',secure:true,session:false,
    expirationDate:2000000000.5,hostOnly:false,httpOnly:true,storeId});
  b.setJar([cookie('SAPISID','1'),cookie('PREF','1'),cookie('SAPISID','0')]);
  await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.find(m=>m.action==='open').cookies,null);  // off by default: nothing sent
  const on=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true,metaRevision:31,menuRevision:19});
  assert.equal(on.ok,true);assert.equal(b.local.signIn,true);
  const sent=b.messages.at(-1);
  assert.equal(sent.action,'signin');assert.equal(sent.metaRevision,31);assert.equal(sent.menuRevision,19);
  assert.deepEqual(sent.value.map(c=>[c.name,c.value,c.expires]),[['SAPISID','v-1',2000000000],['PREF','v-1',2000000000]]);
  assert.equal(Object.keys(sent.value[0]).sort().join(),'domain,expires,name,path,secure,value');
  await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).cookies.length,2);  // fresh cookies on every open
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  assert.equal(b.messages.at(-1).value,null);assert.equal(b.local.signIn,false);
  // Off in every kind of window gives the cookies permission back; the popup asks for it again.
  assert.deepEqual(b.removed,['cookies']);assert.equal(b.apis.has('cookies'),false);
  b.apis.add('cookies');
  b.setJar([cookie('PREF','1')]);
  const signedOut=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(signedOut.ok,false);assert.match(signedOut.error,/Sign in to YouTube/);
  assert.equal(b.local.signIn,false);
  assert.equal((await b.send({type:'signin',video:'Ab3_dE5-gH7',value:true})).ok,false);
  // Account cookies live on .youtube.com (the manifest must grant youtube.com itself).
  b.setJar([cookie('__Secure-3PAPISID','1'),{...cookie('SID','1'),domain:'.google.com'}]);
  const signedIn=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(signedIn.ok,true);
  assert.deepEqual(b.messages.at(-1).value.map(c=>c.name),['__Secure-3PAPISID']);
  // A player that refuses (or cannot be reached) leaves the opt-in off, so later opens send nothing.
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  b.apis.add('cookies');
  b.setResponse({ok:false,error:'Player is busy.'});
  assert.equal((await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true})).ok,false);
  assert.equal(b.local.signIn,false);
  // Incognito keeps its own opt-in: turning it on in a normal window sends nothing from a private one.
  b.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ'});
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(b.local.signIn,true);assert.equal(b.local.signInIncognito,undefined);
  await b.send({type:'connect',url:URL_A},1,URL_A,0,{incognito:true});
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).cookies,null);
});

test('the cookies permission is optional: without it the sign-in stays off and says where to allow it',async()=>{
  const manifest=JSON.parse(read('manifest.json'));
  assert.equal(manifest.permissions.includes('cookies'),false,'not asked for at install');
  assert.deepEqual([...manifest.optional_permissions],['cookies']);
  const b=background();
  const cookie=name=>({name,value:'v',domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'});
  b.setJar([cookie('SAPISID')]);
  b.apis.delete('cookies');
  // An opt-in kept from before the permission was taken back sends nothing, and is turned off.
  b.local.signIn=true;
  await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.find(m=>m.action==='open').cookies,null);
  assert.equal(b.local.signIn,false);
  const refused=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(refused.ok,false);
  assert.match(refused.error,/^Allow the browser sign-in first, in this extension's menu/);
  assert.equal(b.messages.some(m=>m.action==='signin'),false,'nothing reaches the player');
  assert.equal(b.local.signIn,false);
  // Off in one kind of window keeps the permission while the other still has the sign-in on.
  b.apis.add('cookies');b.local.signInIncognito=true;
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  assert.deepEqual(b.removed,[]);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false},1,URL_A,0,{incognito:true});
  assert.deepEqual(b.removed,['cookies']);
  // Taken back in the browser's settings (or the popup) while on: both opt-ins go off, and the player is asked to stop
  // using this browser's sign-in of each kind, naming the video it plays for a player from before.
  b.local.signIn=true;b.local.signInIncognito=true;
  const before=b.messages.length;
  b.permissionRemoved({permissions:['cookies'],origins:[]});await settle();await settle();
  assert.equal(b.local.signIn,false);assert.equal(b.local.signInIncognito,false);
  const dropped=b.messages.slice(before).filter(m=>m.action==='signin');
  assert.deepEqual(dropped.map(m=>[m.value,m.video,m.signer]),[[null,'aqz-KE-bpKQ',b.local.signinIds.signIn],
    [null,'aqz-KE-bpKQ',b.local.signinIds.signInIncognito]]);
});

test('an install or update gives back a cookies permission no sign-in uses, and keeps one in use',async()=>{
  const b=background();
  // A browser update keeps it: the user may have allowed it in the popup a moment ago.
  b.installed('chrome_update');await settle();await settle();
  assert.deepEqual(b.removed,[]);
  b.installed('update');await settle();await settle();
  assert.deepEqual(b.removed,['cookies'],'granted at install by a build that asked for it: given back');
  const c=background();
  c.local.signInIncognito=true;
  c.installed();await settle();await settle();
  assert.deepEqual(c.removed,[]);assert.equal(c.apis.has('cookies'),true);
});

test('the popup asks for the sign-in permission in the click, and gives it back when turned off',async()=>{
  const p=processingPopup({tabUrl:'https://www.youtube.com/watch?v=x'});
  try {
    await flush();
    assert.equal(p.$('signin').getAttribute('aria-checked'),'false');
    assert.match(p.$('signin-state').textContent,/^Use my browser sign-in \(a video's Quality menu\) needs this: it shares/);
    const before=p.log.length;
    p.$('signin').click();
    assert.equal(JSON.stringify(p.log[before]),'["request-permissions",["cookies"]]','requested inside the gesture');
    await flush();
    assert.equal(p.$('signin').getAttribute('aria-checked'),'true');
    assert.match(p.$('signin-state').textContent,/^Allowed\./);
    p.$('signin').click();
    await flush();
    // Taken back: the service worker hears it (permissions.onRemoved) and turns the sign-in off.
    assert.ok(p.log.some(e=>e[0]==='remove-permissions' && e[1].join()==='cookies'));
    assert.equal(p.$('signin').getAttribute('aria-checked'),'false');
  } finally { p.dom.window.close(); }
  const q=processingPopup({allow:false});
  try {
    await flush();
    q.$('signin').click();
    await flush();
    assert.equal(q.$('signin').getAttribute('aria-checked'),'false');
    assert.equal(q.$('signin-state').textContent,'Not allowed: Use my browser sign-in stays off.');
  } finally { q.dom.window.close(); }
  const r=processingPopup({apis:['cookies']});
  try {
    await flush();
    assert.equal(r.$('signin').getAttribute('aria-checked'),'true','an allowed permission shows as on');
  } finally { r.dom.window.close(); }
});

test('the sign-in fits the host message limit, the account cookies first',async()=>{
  const b=background();
  const cookie=(name,size)=>({name,value:'v'.repeat(size),domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'});
  // 60 large cookies (about 240 KB) before the account's own, as an account with many may have.
  b.setJar([...Array.from({length:60},(_,i)=>cookie('EXP'+i,4000)),cookie('SAPISID',40),cookie('__Secure-3PSID',80)]);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  b.local.signIn=true;
  await b.send({type:'connect',url:URL_A});
  const open=b.messages.filter(m=>m.action==='open').at(-1);
  assert.ok(JSON.stringify(open).length<56*1024,'the whole open message stays under the 64 KiB the host reads');
  const names=open.cookies.map(c=>c.name);
  assert.ok(names.includes('SAPISID') && names.includes('__Secure-3PSID'));
  assert.ok(names.length>2 && names.length<62);
  assert.deepEqual(names.filter(n=>n.startsWith('EXP')),names.filter(n=>n.startsWith('EXP')).sort((a,b)=>a.slice(3)-b.slice(3)));
});

test('the sign-in budget counts UTF-8 bytes: cookies past ASCII still fit the host message',async()=>{
  const b=background();
  const cookie=(name,value)=>({name,value,domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'});
  // 3 bytes a character in UTF-8: 12 KB a cookie.
  b.setJar([cookie('SAPISID','a1'),...Array.from({length:20},(_,i)=>cookie('EXP'+i,'€'.repeat(4000)))]);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  b.local.signIn=true;
  await b.send({type:'connect',url:URL_A});
  const open=b.messages.filter(m=>m.action==='open').at(-1);
  assert.ok(Buffer.byteLength(JSON.stringify(open.cookies),'utf8')<=48*1024,'the cookies keep to their 48 KiB');
  assert.ok(Buffer.byteLength(JSON.stringify(open),'utf8')<64*1024,'the whole open message fits the 64 KiB the host reads');
  assert.equal(open.cookies[0].name,'SAPISID');
  assert.equal(open.cookies.length,1+4);     // 48 KiB holds four of 12 KB (counted as 1 byte each: 12)
});

test('the take-over texts say what to do: turn on the switch (the desktop player has no Play for it)',()=>{
  for(const file of ['background.js','content.js']) {
    assert.doesNotMatch(read(file),/Click Play/);
  }
  assert.match(read('background.js'),/Another tab is playing in the desktop player\. Turn on the switch to play this video there\./);
  assert.match(read('content.js'),/Another video was opened in the desktop player\. Turn on the switch to play this one there\./);
  // One wording for the switch wherever a message names it, the host's and the closing player's included.
  assert.match(fs.readFileSync('luxacris/browser_bridge.py','utf8'),/The desktop player is closed\. Turn on the switch to start it again\./);
  for(const text of [read('background.js'),read('content.js'),fs.readFileSync('luxacris/native_host.py','utf8'),
    fs.readFileSync('luxacris/browser_bridge.py','utf8')])
    assert.doesNotMatch(text,/Lux Acris switch|switch on the page/);
});

test('an older running player gets a restart instruction before opening new media',async()=>{
  const b=background();b.setResponse({ok:true,protocol:3});
  const response=await b.send({type:'connect',url:URL_A});
  assert.equal(response.ok,false);
  assert.match(response.error,/Restart the desktop player/);
  assert.equal(b.messages.some(m=>m.action==='open'),false);
  assert.equal(b.storage.ownerTab,undefined);
});

test('playback shortcuts preserve keyboard activation of buttons and comment editing',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  for(const element of [p.w.document.getElementById('like'),p.w.document.querySelector('.ytp-settings-button')]) {
    const event=new p.w.KeyboardEvent('keydown',{key:' ',bubbles:true,cancelable:true});
    element.dispatchEvent(event);assert.equal(event.defaultPrevented,false);
  }
  const editor=p.w.document.createElement('div');editor.setAttribute('contenteditable','');
  p.w.document.body.appendChild(editor);
  editor.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'b',bubbles:true,cancelable:true}));
  assert.equal(p.calls.filter(m=>['pause','compare'].includes(m.type)).length,0);
  p.dom.window.close();
});

test('return immediately after navigation releases the owned stream without seeking the new page',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  await b.send({type:'disconnect'},1,URL_B);
  assert.equal(b.messages.at(-1).video,'aqz-KE-bpKQ');
  assert.equal(b.storage.ownerVideo,undefined);
  const p=page();await settle();p.el('connect').click();await settle();
  p.w.history.pushState({},'',URL_B);p.video.currentTime=9;
  p.el('back').click();await settle();
  assert.equal(p.video.currentTime,9);
  assert.equal(p.playing(),true);
  assert.equal(p.video.muted,false);
  p.dom.window.close();
});

test('overlay frames retain an unfocused active tab but hide inactive tabs',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.find(m=>m.action==='open').mode,'attached');
  const value={visible:true,title:'Example - YouTube'};
  assert.equal((await b.send({type:'overlay',value},2)).released,true);
  await b.send({type:'overlay',value});assert.equal(b.messages.at(-1).value.visible,true);
  const token=b.messages.at(-1).value.windowToken;
  b.setFocus(false);await b.send({type:'overlay',value});assert.equal(b.messages.at(-1).value.visible,true);
  assert.equal(b.messages.at(-1).value.focused,false);
  assert.equal(b.messages.at(-1).value.windowToken,token);
  b.setFocus(true,false);await b.send({type:'overlay',value});assert.equal(b.messages.at(-1).value.visible,false);
  b.setFocus(true);await b.send({type:'mode',video:'aqz-KE-bpKQ',value:'detached'});
  assert.equal(b.storage.preferredMode,'detached');
  await b.send({type:'disconnect'});await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.at(-1).mode,'detached');
});

test('attached mode preserves browser fullscreen and offers detach without reopening media',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:true});
  p.el('connect').click();await settle();
  assert.equal(p.w.document.querySelector('#movie_player').classList.contains('luxacris-attached'),true);
  // YouTube's poster for the never-started page video must not show through
  // the overlay's cutouts (control strip, a menu closing); black shows instead.
  const poster=p.w.document.createElement('div');poster.className='ytp-cued-thumbnail-overlay';
  p.w.document.querySelector('#movie_player').appendChild(poster);
  assert.equal(p.w.getComputedStyle(poster).display,'none');
  const key=new p.w.KeyboardEvent('keydown',{key:'f',bubbles:true,cancelable:true});
  p.w.document.body.dispatchEvent(key);
  assert.equal(key.defaultPrevented,false);
  const doubleClick=new p.w.MouseEvent('dblclick',{bubbles:true,cancelable:true});
  p.video.dispatchEvent(doubleClick);assert.equal(doubleClick.defaultPrevented,false);
  assert.equal(p.calls.filter(m=>m.type==='fullscreen').length,0);
  p.w.document.querySelector('.ytp-settings-button').click();
  const choose=text=>[...p.w.document.querySelectorAll('.luxacris-menu button')].find(b=>b.textContent.includes(text)).click();
  choose('Playback location');choose('Detached window');await settle();
  assert.equal(p.calls.find(m=>m.type==='mode').value,'detached');
  assert.equal(p.calls.filter(m=>m.type==='connect').length,1);
  assert.equal(p.w.document.querySelector('#movie_player').classList.contains('luxacris-attached'),false);
  p.dom.window.close();
});

test('switching off leaves native settings structure and click handling untouched',async()=>{
  const p=page();await settle();
  const panel=p.w.document.querySelector('.ytp-settings-menu:not(.luxacris-menu)'),before=panel.innerHTML;
  let opened=0;p.w.document.querySelector('.ytp-settings-button').addEventListener('click',()=>opened++);
  p.w.document.querySelector('.ytp-settings-button').click();assert.equal(opened,1);
  p.el('connect').click();await settle();
  p.w.document.querySelector('.ytp-settings-button').click();assert.equal(opened,1);
  p.el('back').click();await settle();
  p.w.document.querySelector('.ytp-settings-button').click();assert.equal(opened,2);
  assert.equal(panel.innerHTML,before);
  assert.equal(p.w.document.querySelector('.luxacris-menu').hidden,true);
  p.dom.window.close();
});

test('hover preview picks the right sheet and cell without changing playback',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',duration:100,position:42,
    storyboard:{width:160,height:90,columns:5,rows:5,fps:1,sheets:['https://i.ytimg.com/0.jpg','https://i.ytimg.com/1.jpg','https://i.ytimg.com/2.jpg','https://i.ytimg.com/3.jpg']}});
  p.el('connect').click();await settle();
  const doc=p.w.document,player=doc.querySelector('#movie_player'),bar=doc.querySelector('.luxacris-timeline');
  player.getBoundingClientRect=()=>({left:0,top:0,width:1000,height:600,bottom:600});
  bar.getBoundingClientRect=()=>({left:0,top:540,width:1000,height:16,bottom:556});
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX:320}));
  const card=doc.querySelector('.luxacris-preview'),img=card.querySelector('img');
  assert.equal(card.hidden,false);assert.equal(card.textContent,'0:32');
  assert.equal(p.w.getComputedStyle(card.querySelector('.luxacris-preview-time')).fontVariantNumeric,'tabular-nums');
  assert.equal(img.src,'https://i.ytimg.com/1.jpg');
  function loaded(width,height){
    Object.defineProperties(img,{complete:{configurable:true,value:true},
      naturalWidth:{configurable:true,value:width},naturalHeight:{configurable:true,value:height}});
    img.dispatchEvent(new p.w.Event('load'));
  }
  loaded(800,450);
  assert.equal(img.style.left,'-384px');assert.equal(img.style.top,'-108px');
  assert.equal(p.calls.some(m=>m.type==='seek'),false);
  bar.dispatchEvent(new p.w.MouseEvent('pointerleave'));assert.equal(card.hidden,true);
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX:1000}));
  assert.equal(img.src,'https://i.ytimg.com/3.jpg');assert.equal(card.textContent,'1:40');
  const crop=img.parentElement;
  // While the new image loads, the browser can still report the old image's dimensions.
  Object.defineProperty(img,'complete',{configurable:true,value:false});
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX:1000}));
  assert.equal(crop.hidden,true);
  loaded(480,90); // the final image has just three thumbnails in one row
  assert.equal(crop.hidden,true);
  bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX:760}));
  assert.equal(crop.hidden,false);
  assert.deepEqual([img.style.width,img.style.height,img.style.left,img.style.top],
    ['576px','108px','-192px','0px']);
  for(const clientX of [790,800]){
    bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX}));
    assert.equal(crop.hidden,true);
    assert.equal(card.hidden,false);
  }
  p.el('back').click();await settle();assert.equal(card.hidden,true);
  p.dom.window.close();
});

test('hover preview retries a failed image only on a new hover',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',duration:8,position:0,
    storyboard:{width:160,height:90,columns:5,rows:5,fps:1,sheets:['https://i.ytimg.com/0.jpg']}});
  p.el('connect').click();await settle();
  const bar=p.w.document.querySelector('.luxacris-timeline'),card=p.w.document.querySelector('.luxacris-preview');
  bar.getBoundingClientRect=()=>({left:0,top:540,width:1000});
  const move=()=>bar.dispatchEvent(new p.w.MouseEvent('pointermove',{bubbles:true,clientX:500}));
  const leave=()=>bar.dispatchEvent(new p.w.MouseEvent('pointerleave'));
  const img=card.querySelector('img'),crop=img.parentElement;
  move();
  assert.equal(img.src,'https://i.ytimg.com/0.jpg');
  const changes=new p.w.MutationObserver(()=>{});
  changes.observe(img,{attributes:true,attributeFilter:['src']});
  Object.defineProperties(img,{complete:{configurable:true,value:false},
    naturalWidth:{configurable:true,value:0},naturalHeight:{configurable:true,value:0}});
  leave();move();  // still loading
  assert.equal(changes.takeRecords().length,0);
  Object.defineProperty(img,'complete',{configurable:true,value:true});
  img.dispatchEvent(new p.w.Event('error'));
  move();move();
  assert.equal(card.textContent,'0:04');assert.equal(crop.hidden,true);
  assert.equal(changes.takeRecords().length,0);
  leave();move();
  assert.equal(changes.takeRecords().length,1);
  Object.defineProperties(img,{naturalWidth:{value:800},naturalHeight:{value:450}});
  img.dispatchEvent(new p.w.Event('load'));
  leave();move();
  assert.equal(crop.hidden,false);assert.equal(changes.takeRecords().length,0);
  changes.disconnect();p.dom.window.close();
});

test('overlay geometry clips player UI, survives focus loss, and hides a background tab',async()=>{
  const p=page();await settle();
  Object.defineProperty(p.w.document,'hasFocus',{value:()=>true,configurable:true});
  Object.defineProperty(p.w.document,'visibilityState',{value:'visible',configurable:true});
  const r={left:10,top:20,right:810,bottom:470,width:800,height:450};
  p.w.document.querySelector('#movie_player').getBoundingClientRect=()=>r;
  const bar=p.w.document.createElement('div');bar.className='ytp-chrome-bottom';
  bar.style.opacity='1';bar.getBoundingClientRect=()=>({left:10,top:410,right:810,bottom:470,width:800,height:60});
  p.w.document.querySelector('.ytp-chrome-bottom').replaceWith(bar);
  const tracker=p.w.LuxAcrisOverlay();const frame=tracker.frame(true);
  assert.equal(frame.visible,true);assert.equal(frame.rect.width,800);
  // The page's scroll outside full screen (the player keeps a report for a size only for the page at its scroll).
  Object.defineProperty(p.w,'scrollY',{value:300,configurable:true});
  assert.deepEqual([...tracker.frame(true).scroll],[0,300]);
  assert.equal(frame.rect.height,380); // Fit the entire picture above controls; never crop subtitles.
  assert.ok(frame.holes.some(h=>h.y===400 && h.height===70));
  // Fullscreen keeps one picture size whether or not the controls show: visible
  // controls overlay its bottom as a hole instead of shrinking it.
  const player=p.w.document.querySelector('#movie_player');
  player.classList.add('luxacris-attached','ytp-fullscreen');
  const shown=tracker.frame(true);
  assert.equal(shown.rect.height,450);assert.equal(shown.scroll,null);
  assert.ok(shown.holes.some(h=>h.y===400 && h.height===70));
  player.classList.add('luxacris-controls-idle');
  const idle=tracker.frame(true);
  assert.deepEqual(idle.rect,shown.rect);
  assert.equal(idle.holes.some(h=>h.y===400 && h.height===70),false);
  player.classList.remove('ytp-fullscreen','luxacris-controls-idle');
  Object.defineProperty(p.w.document,'hasFocus',{value:()=>false});
  assert.equal(tracker.frame(true).visible,true);
  Object.defineProperty(p.w.document,'visibilityState',{value:'hidden'});
  assert.equal(tracker.frame(true).visible,false);
  p.dom.window.close();
});

test('Firefox\'s overlay frame says where the page is on the screen, Chromium\'s nothing of it',async()=>{
  const p=page();await settle();
  try {
    Object.defineProperty(p.w.document,'visibilityState',{value:'visible',configurable:true});
    p.w.document.querySelector('#movie_player').getBoundingClientRect=()=>({left:10,top:20,right:810,bottom:470,width:800,height:450});
    const tracker=p.w.LuxAcrisOverlay();
    assert.equal(tracker.frame(true).visible,true);
    assert.equal('screen' in tracker.frame(true),false);
    // Firefox's window.mozInnerScreenX/Y: the viewport's top left on the screen, in CSS pixels
    p.w.matchMedia=()=>({matches:false});
    p.w.mozInnerScreenX=8;p.w.mozInnerScreenY=86.4;
    assert.deepEqual({...tracker.frame(true).screen},{x:8,y:86.4});
    assert.equal('screen' in tracker.frame(false),false);
  } finally {p.dom.window.close();}
});

test('the worker hands Firefox\'s place on the screen to the player as the page gave it',async()=>{
  const frame={visible:true,title:'Video - YouTube',dpr:2.5,width:1280,height:649,rect:{x:0,y:56,width:1280,height:720},
    holes:[],screen:{x:8,y:86.4}};
  for(const firefox of [true,false]) {
    const b=background({firefox});
    await b.send({type:'connect',url:URL_A});
    await b.send({type:'overlay',value:frame,pageFocus:true});
    const sent=b.messages.at(-1);
    assert.equal(sent.action,'overlay');
    assert.deepEqual({...sent.value,screen:{...sent.value.screen}},{...frame,windowToken:sent.value.windowToken,focused:true});
  }
});

test('Firefox hides the picture while the page has lost the focus within its focused window (the address bar)',async()=>{
  const frame={visible:true,title:'Video - YouTube',dpr:1,width:800,height:600,rect:{x:0,y:0,width:640,height:360},holes:[]};
  for(const [firefox,windowFocus,pageFocus,shown] of [[true,true,false,false],[true,true,true,true],
    [true,false,false,true],[false,true,false,true],[true,true,undefined,true]]) {
    const b=background({firefox});
    await b.send({type:'connect',url:URL_A});
    b.setFocus(windowFocus);
    await b.send({type:'overlay',value:frame,pageFocus});
    assert.equal(b.messages.at(-1).value.visible,shown,JSON.stringify([firefox,windowFocus,pageFocus]));
  }
});

test('the page reads its place again where the player did not take it, and sends its own focus',async()=>{
  const p=page(URL_A,{firefox:true});await settle();
  try {
    Object.defineProperty(p.w.document,'visibilityState',{value:'visible',configurable:true});
    Object.defineProperty(p.w.document,'hasFocus',{value:()=>false,configurable:true});
    p.w.matchMedia=()=>({matches:false});
    p.w.mozInnerScreenX=8;p.w.mozInnerScreenY=86;
    p.w.document.querySelector('#movie_player').getBoundingClientRect=()=>({left:0,top:56,right:640,bottom:416,width:640,height:360});
    let again=1;
    p.setHook(msg=>msg.type==='overlay' ? {ok:true,readAgain:again-- > 0}
      : msg.type==='session' ? {ok:true,active:false} : {ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',
        position:42,duration:100,paused:false,speed:1.5,mode:'attached'});
    p.el('connect').click();await settle();
    await new Promise(r=>setTimeout(r,100));await settle();
    const frames=p.calls.filter(m=>m.type==='overlay');
    assert.equal(frames.length,2,'the first place not taken is read again, once');
    assert.deepEqual(frames.map(m=>m.pageFocus),[false,false]);
    assert.deepEqual({...frames[1].value.screen},{x:8,y:86});
  } finally {p.dom.window.close();}
});

test('a closed connection says why: Firefox\'s reason comes on the port, Chromium\'s in runtime.lastError',async()=>{
  const hint=' If it keeps happening, run the Lux Acris installer again and choose this browser\'s connection'+
    ' (or, from a source checkout, run install-browser.ps1).';
  for(const [firefox,port,lastError,said] of [
    [true,{error:{message:'No such native application com.luxacris.player'}},undefined,'No such native application com.luxacris.player'],
    [false,{error:null},{message:'Specified native messaging host not found.'},'Specified native messaging host not found.'],
    [true,{error:null},undefined,'Native player connection closed.']]) {
    const b=background({firefox});b.silence();
    const reply=b.send({type:'log'});
    for(let i=0;i<10;i++) await settle();
    assert.equal(b.messages.at(-1).action,'log');
    b.runtime.lastError=lastError;b.closePort(port);delete b.runtime.lastError;
    assert.deepEqual({...await reply},{ok:false,error:said+hint});
  }
});

test('transparent popup ancestors cannot cut a full-screen hole in native playback',async()=>{
  const p=page();await settle();
  try {
    const doc=p.w.document;
    Object.defineProperty(doc,'hasFocus',{value:()=>true,configurable:true});
    Object.defineProperty(doc,'visibilityState',{value:'visible',configurable:true});
    const player=doc.querySelector('#movie_player');
    const rect={left:0,top:0,right:640,bottom:360,width:640,height:360};
    player.getBoundingClientRect=()=>rect;
    const wrapper=doc.createElement('div');wrapper.style.opacity='0';
    const dialog=doc.createElement('div');dialog.setAttribute('role','dialog');dialog.style.opacity='1';
    dialog.getBoundingClientRect=()=>rect;wrapper.appendChild(dialog);player.appendChild(wrapper);
    const tracker=p.w.LuxAcrisOverlay();
    assert.equal(tracker.frame(true).holes.length,0);
    wrapper.style.opacity='1';
    assert.equal(tracker.frame(true).holes.length,1,'A visible dialog must still appear above the native surface');
  } finally {p.dom.window.close();}
});

test('overlay watchdog recovery uses the final native position and original pause intent',async()=>{
  const p=page();await settle();p.el('connect').click();await settle();
  p.setResponse({ok:true,video:'aqz-KE-bpKQ',position:54,duration:100,speed:1.5,paused:false,error:'Lost contact with the YouTube tab.'});
  await p.tick();await settle();
  assert.equal(p.video.currentTime,54);
  assert.equal(p.playing(),true);
  assert.equal(p.video.muted,false);
  assert.equal(p.el('connect').getAttribute('aria-checked'),'false');
  p.dom.window.close();
});

test('caption shortcuts stay small, More exposes other tracks, and CC toggles captions',async()=>{
  const p=page();await settle();
  p.w.document.documentElement.lang='de-DE';
  const base={ok:true,loaded:true,video:'aqz-KE-bpKQ',subtitle:'no',subtitleMenu:{
    primary:[{id:'no',name:'Off'},{id:2,name:'Russian · Original'},{id:1,name:'English'},{id:3,name:'German · Account'}],
    more:[{id:4,name:'French'},{id:5,name:'Italian'}]}};
  p.setResponse(base);
  const cc=p.w.document.createElement('button');cc.className='ytp-subtitles-button';
  p.w.document.querySelector('#movie_player').appendChild(cc);
  p.el('connect').click();await settle();
  assert.equal(p.calls.find(m=>m.type==='connect').language,'de-DE');
  const menu=p.w.document.querySelector('.luxacris-menu');
  const choose=text=>[...menu.querySelectorAll('button')].find(b=>b.textContent.includes(text)).click();
  const subtitleCalls=()=>p.calls.filter(m=>m.type==='subtitle').map(m=>m.value);
  // CC turns the first available shortcut on, never opening the settings menu.
  cc.click();await settle();
  assert.equal(menu.hidden,true);assert.deepEqual(subtitleCalls(),[2]);
  assert.equal(cc.getAttribute('aria-pressed'),'true');
  assert.equal(cc.dataset.luxacrisCc,'on'); // our visible marker; newer YouTube bars ignore aria-pressed
  // Track choice lives in Settings > Subtitles/CC, including More languages.
  p.w.document.querySelector('.ytp-settings-button').click();choose('Subtitles/CC');
  assert.match(menu.textContent,/German · Account/);assert.doesNotMatch(menu.textContent,/French/);
  choose('More languages');choose('French');await settle();
  assert.deepEqual(subtitleCalls(),[2,4]);
  // Off, then back on with the last-used track; the c key toggles and closes an open menu.
  cc.click();await settle();
  assert.equal(subtitleCalls().at(-1),'no');assert.equal(cc.getAttribute('aria-pressed'),'false');
  assert.equal(cc.dataset.luxacrisCc,'off');
  p.w.document.querySelector('.ytp-settings-button').click();
  p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'c',bubbles:true,cancelable:true}));await settle();
  assert.equal(menu.hidden,true);assert.equal(subtitleCalls().at(-1),4);
  // Switching the player off restores YouTube's own CC state.
  p.el('back').click();await settle();
  assert.equal(cc.hasAttribute('aria-pressed'),false);
  assert.equal(cc.hasAttribute('data-luxacris-cc'),false);
  p.dom.window.close();
});

test('quality lists only the source resolutions, with Premium as its own choice',async()=>{
  const p=page();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',quality:0,videoHeight:1080,qualities:[
    {value:0,label:'Auto'},{value:'premium',label:'1080p Premium'},{value:1080,label:'1080p'},{value:720,label:'720p'}]});
  await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();
  const quality=menu.querySelector('[data-setting=quality]');
  assert.match(quality.textContent,/Auto · 1080p/);
  quality.click();
  const names=[...menu.querySelectorAll('[role=menuitemradio] .luxacris-name')].map(n=>n.textContent);
  assert.deepEqual(names,['Auto','1080p Premium','1080p','720p']);
  assert.doesNotMatch(menu.textContent,/2160p/);
  [...menu.querySelectorAll('button')].find(b=>b.textContent.includes('1080p Premium')).click();await settle();
  assert.equal(p.calls.find(m=>m.type==='quality').value,'premium');
  p.dom.window.close();
});

test('the quality page\'s sign-in switch names no stream it gives: the list is what YouTube lists',async()=>{
  const p=page();
  const state={ok:true,loaded:true,video:'aqz-KE-bpKQ',quality:0,signedIn:false,qualities:[{value:0,label:'Auto'},{value:1080,label:'1080p'}]};
  p.setResponse(state);await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();
  menu.querySelector('[data-setting=quality]').click();
  const row=()=>[...menu.querySelectorAll('.luxacris-toggle-row')].find(b=>b.textContent.includes('Use my browser sign-in'));
  assert.equal(row().getAttribute('aria-checked'),'false');assert.equal(row().textContent,'Use my browser sign-in');
  assert.equal(row().title,'Shares this browser\u2019s YouTube sign-in with the desktop player on this PC, '+
    'for the streams your account may play. Turning this off tells the player to stop using and delete its sign-in file.');
  let answer;
  p.setHook(msg=>msg.type==='signin' ? new Promise(resolve=>answer=resolve) : {...state});
  row().click();
  const settings=p.w.document.querySelector('.ytp-settings-button');
  settings.click();settings.click();menu.querySelector('[data-setting=quality]').click();
  assert.equal(row().getAttribute('aria-checked'),'false','still off while the desktop player decides');
  answer({...state,signedIn:true});await settle();
  p.setHook(null);
  assert.equal(menu.querySelector('.luxacris-page-note'),null);
  assert.equal(p.calls.find(m=>m.type==='signin').value,true);
  assert.equal(row().getAttribute('aria-checked'),'true');
  assert.doesNotMatch(menu.textContent,/Premium/);
  // The reload's quality list arrives later and refreshes the open page.
  p.setResponse({...state,signedIn:true,qualities:[{value:0,label:'Auto'},{value:'premium',label:'1080p Premium'},{value:1080,label:'1080p'}]});
  await p.tick();await settle();
  assert.match(menu.textContent,/1080p Premium/);assert.equal(row().textContent,'Use my browser sign-in');
  p.setResponse(state);row().click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='signin').value,false);
  assert.equal(row().getAttribute('aria-checked'),'false');
  p.dom.window.close();
});

const writeFailure='Your sign-in is not used: its file could not be written (Access denied)';
const signinStatus={ok:true,loaded:true,video:'aqz-KE-bpKQ',signedIn:false};
const signinJar=[{name:'SAPISID',value:'made-up',domain:'.youtube.com',path:'/',session:true,storeId:'1'}];

async function signinQuality(b,p) {
  p.setHook(msg=>b.send(msg));await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu'),settings=p.w.document.querySelector('.ytp-settings-button');
  const open=()=>{settings.click();menu.querySelector('[data-setting=quality]').click();};
  let now=Date.now();p.w.Date.now=()=>now;
  open();
  return {row:()=>menu.querySelector('[role=menuitemcheckbox]'),reopen:()=>{settings.click();open();},
    poll:async()=>{now+=1000;await p.tick();await settle();}};
}

for(const [failure,nativeReply,value,tip] of [
  ['no account cookies',null,'No account cookies received',
    'The browser supplied no YouTube account cookies. Sign in to YouTube in this browser if needed and try again.'],
  ['an unreadable cookie store',null,'Cookies unavailable','The browser could not read the YouTube sign-in for this tab. Try again.'],
  ['a refused request',{ok:false,error:'Player is busy.'},'Request failed','Player is busy.'],
  ['an unwritable file',{ok:true,signedIn:false,signinError:writeFailure},'File not written',writeFailure],
  ['a player that reports only Off',{ok:true,signedIn:false,loading:true,error:'Playback error'},'Sign-in unavailable',
    'The desktop player could not use your browser sign-in.']
]) test(`the Quality switch explains ${failure} on its row at the reply`,async t=>{
  const b=background({firstParty:failure==='an unreadable cookie store'}),p=page();t.after(()=>p.dom.window.close());
  b.setResponse(signinStatus);
  const q=await signinQuality(b,p);
  if(nativeReply) {b.setJar(signinJar);b.setResponse(nativeReply);}
  q.row().focus();q.row().click();await settle();
  assert.equal(q.row().getAttribute('aria-checked'),'false');
  assert.equal(q.row().querySelector('.luxacris-value').textContent,value);
  assert.equal(q.row().title,tip);assert.equal(p.w.document.activeElement,q.row());
  assert.equal(p.w.document.querySelector('.luxacris-page-note'),null);
  b.setResponse({...signinStatus,loading:nativeReply?.loading,signinError:nativeReply?.signinError});await q.poll();q.reopen();
  assert.equal(q.row().querySelector('.luxacris-value').textContent,value);
});

test('a later status reports the write failure after the click answer was lost',async t=>{
  const b=background(),p=page();t.after(()=>p.dom.window.close());b.setJar(signinJar);b.setResponse(signinStatus);
  const q=await signinQuality(b,p);
  b.setResponse({ok:false,error:'The desktop player did not respond.'});q.row().click();await settle();
  assert.notEqual(b.local.signIn,true);
  b.setResponse({...signinStatus,signinError:writeFailure});await q.poll();
  assert.equal(q.row().getAttribute('aria-checked'),'false');
  assert.equal(q.row().querySelector('.luxacris-value').textContent,'File not written');assert.equal(q.row().title,writeFailure);
});

for(const [cause,options,jar,issue] of [
  ['a write failure',{},signinJar,'File not written'],
  ['missing account cookies',{},[],'No account cookies received'],
  ['an unreadable store',{firstParty:true},signinJar,'Cookies unavailable']
]) test(`Quality explains a saved sign-in that opens unsigned after ${cause}`,async t=>{
  const b=background(options),p=page();t.after(()=>p.dom.window.close());
  b.local.signIn=true;b.setJar(jar);
  b.setResponse({...signinStatus,loaded:false,loading:true,signinError:cause==='a write failure' ? writeFailure : null});
  const q=await signinQuality(b,p);
  for(const redraw of [()=>{},q.poll,q.reopen]) {
    await redraw();
    assert.equal(q.row().getAttribute('aria-checked'),'false');
    assert.equal(q.row().querySelector('.luxacris-value').textContent,issue);
  }
});

test('granting access again leaves a cleared desktop write error off the row',async t=>{
  const b=background(),p=page();t.after(()=>p.dom.window.close());b.setJar(signinJar);b.setResponse(signinStatus);
  const q=await signinQuality(b,p);
  b.setResponse({...signinStatus,signinError:writeFailure});q.row().click();await settle();
  assert.equal(q.row().title,writeFailure);
  b.setResponse(signinStatus);b.apis.delete('cookies');b.permissionRemoved({permissions:['cookies']});
  await q.poll();assert.match(q.row().textContent,/Permission needed/);
  assert.equal(b.messages.findLast(m=>m.action==='signin').value,null);
  b.apis.add('cookies');await q.poll();
  assert.equal(q.row().getAttribute('aria-checked'),'false');
  assert.equal(q.row().querySelector('.luxacris-value').textContent,'');
});

test('granting access in the toolbar enables the Quality switch on the next status',async t=>{
  const b=background(),p=page();t.after(()=>p.dom.window.close());
  b.setResponse(signinStatus);
  const q=await signinQuality(b,p);
  b.apis.delete('cookies');q.row().click();await settle();  // the last status preceded the withdrawal
  assert.ok(q.row().disabled);assert.match(q.row().textContent,/Permission needed/);
  assert.match(q.row().title,/Allow the browser sign-in first/);
  b.apis.add('cookies');await q.poll();q.reopen();
  assert.equal(q.row().disabled,false);assert.equal(q.row().querySelector('.luxacris-value').textContent,'');
});

test('a refused video open leaves the playing tab its sign-in explanation',async()=>{
  const b=background();b.local.signIn=true;b.setResponse(signinStatus);
  const original=await b.send({type:'connect',url:URL_A});
  assert.equal(original.signinIssue.value,'No account cookies received');
  b.setResponse({ok:false,error:'Player busy.'});
  await b.send({type:'connect',url:URL_B},2,URL_B,0,{incognito:true});
  b.setResponse(signinStatus);
  assert.equal((await b.send({type:'status'})).signinIssue.value,'No account cookies received');
});

test('a double click waits for one confirmed sign-in and the next video uses it',async t=>{
  const b=background(),p=page();t.after(()=>p.dom.window.close());b.setJar(signinJar);b.setResponse(signinStatus);
  const q=await signinQuality(b,p);
  let finish;
  p.setHook(msg=>msg.type==='signin' ? new Promise(resolve=>{finish=async()=>resolve(await b.send(msg));}) : b.send(msg));
  q.row().click();q.reopen();q.row().click();
  assert.equal(q.row().getAttribute('aria-busy'),'true');assert.equal(q.row().getAttribute('aria-disabled'),'true');
  assert.match(q.row().textContent,/Waiting/);
  assert.deepEqual(p.calls.filter(m=>m.type==='signin').map(m=>m.value),[true]);
  b.setResponse({...signinStatus,loading:true,loaded:false,signedIn:true});await finish();await settle();
  assert.equal(q.row().getAttribute('aria-checked'),'true');assert.equal(b.local.signIn,true);
  await b.send({type:'connect',url:URL_B},1,URL_B);
  assert.equal(b.messages.at(-1).cookies.length,1);
});

test('a private tab without a cookie store reads nothing',async()=>{
  const b=background();b.local.signInIncognito=true;b.setJar([{...signinJar[0],storeId:undefined}]);
  const open=await b.send({type:'connect',url:URL_A},5,URL_A,0,{incognito:true});
  assert.equal(open.signinIssue.value,'Cookies unavailable');assert.deepEqual(b.cookieQueries,[]);
  assert.equal(b.messages.at(-1).cookies,null);
});

test('disconnecting hides the previous quality list until the release is answered',async t=>{
  const p=page();t.after(()=>p.dom.window.close());p.setResponse({...signinStatus,qualities:[{value:720,label:'720p'}]});
  await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();menu.querySelector('[data-setting=quality]').click();
  let finish;p.setHook(msg=>msg.type==='disconnect'?new Promise(r=>finish=r):signinStatus);
  p.el('connect').click();await settle();assert.doesNotMatch(menu.textContent,/720p/);
  finish(signinStatus);await settle();
});

test('a queued open in an older player leaves the choice ready for the next video',async()=>{
  const b=background();b.local.signIn=true;b.setJar(signinJar);
  b.setResponse({...signinStatus,loaded:false,loading:true});
  const first=await b.send({type:'connect',url:URL_A});
  assert.equal(first.signedIn,false);assert.equal(first.signinIssue,null);
  await b.send({type:'connect',url:URL_B},1,URL_B);
  assert.equal(b.messages.at(-1).cookies.length,1);
  b.setResponse({...signinStatus,video:'Ab3_dE5-gH7'});
  assert.equal((await b.send({type:'status'},1,URL_B)).signinIssue.value,'Sign-in unavailable');
  b.setResponse({...signinStatus,video:'Ab3_dE5-gH7',signedIn:true});
  assert.equal((await b.send({type:'status'},1,URL_B)).signinIssue,null);
});

test('a confirmed sign-in clears the previous browser explanation',async()=>{
  const b=background();b.local.signIn=true;b.setResponse(signinStatus);
  assert.equal((await b.send({type:'connect',url:URL_A})).signinIssue.value,'No account cookies received');
  b.setResponse({...signinStatus,signedIn:true});await b.send({type:'status'});
  b.setResponse(signinStatus);assert.equal((await b.send({type:'status'})).signinIssue.value,'Sign-in unavailable');
});

test('a click the extension cannot answer says why',async t=>{
  const p=page();t.after(()=>p.dom.window.close());
  p.setResponse(signinStatus);await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();menu.querySelector('[data-setting=quality]').click();
  p.setHook(msg=>msg.type==='signin' ? {ok:false,error:'Extension reloaded. Refresh this YouTube tab.'} : {...signinStatus});
  menu.querySelector('[role=menuitemcheckbox]').click();await settle();
  const row=menu.querySelector('[role=menuitemcheckbox]');
  assert.equal(row.querySelector('.luxacris-value').textContent,'Request failed');
  assert.equal(row.title,'Extension reloaded. Refresh this YouTube tab.');
});
test('the Quality page opened while the video loads shows its list once loaded',async t=>{
  const p=page();t.after(()=>p.dom.window.close());
  const qualities=[{value:0,label:'Auto'},{value:1080,label:'1080p'}];
  p.setResponse({...signinStatus,qualities});await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  p.setResponse({...signinStatus,qualities,loaded:false,loading:true});now+=1000;await p.tick();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();menu.querySelector('[data-setting=quality]').click();
  assert.match(menu.textContent,/Opening in the desktop player/);
  menu.querySelector('[role=menuitemcheckbox]').focus();
  p.setResponse({...signinStatus,qualities});now+=1000;await p.tick();await settle();
  assert.doesNotMatch(menu.textContent,/Opening in the desktop player/);assert.match(menu.textContent,/1080p/);
  assert.equal(p.w.document.activeElement,menu.querySelector('[role=menuitemcheckbox]'));
});
for(const fails of [false,true]) test(`Quality waits for the next video until the open ${fails?'fails':'succeeds'}`,async t=>{
  const p=page();t.after(()=>p.dom.window.close());
  const state={...signinStatus,qualities:[{value:720,label:'720p'}],signinIssue:{value:'No account cookies received'}};
  p.setResponse(state);await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  p.w.document.querySelector('.ytp-settings-button').click();menu.querySelector('[data-setting=quality]').click();
  assert.match(menu.textContent,/720p/);assert.match(menu.textContent,/No account cookies/);
  let answer;
  p.setHook(msg=>msg.type==='connect' ? new Promise(resolve=>answer=resolve) : {...state});
  const waiting=()=>{
    assert.match(menu.textContent,/Switching playback/);
    assert.doesNotMatch(menu.textContent,/720p|No account cookies/);
    assert.equal(menu.querySelector('[role=menuitemcheckbox]'),null);
  };
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));waiting();
  p.w.history.pushState({},'',URL_B);p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));waiting();
  const connecting=p.tick();await settle();waiting();
  const error='The desktop player did not respond.';
  answer(fails?{ok:false,error}:{...signinStatus,video:'Ab3_dE5-gH7',qualities:[{value:1080,label:'1080p'}]});
  await connecting;await settle();
  assert.ok(menu.textContent.includes(fails?error:'1080p'));
  assert.doesNotMatch(menu.textContent,/Switching playback|720p|No account cookies/);
});

// The Offs the extension owes the player (background.js, owe and settle): each names this browser's own sign-in, its
// signer, and stays owed until the player answers it.
const STILL_IN_USE='The desktop player is still using a browser sign-in. Turn the switch off again or close the desktop player.';
const offs=(b,from=0)=>b.messages.slice(from).filter(m=>m.action==='signin' && m.value===null);
const owed=b=>[...(b.local.signinOwed||[])];
async function signedInTab(b,tab={}) {
  b.setJar(signinJar);b.setResponse({...signinStatus,signedIn:true,playId:'a'.repeat(32)});
  await b.send({type:'connect',url:URL_A},1,URL_A,0,tab);
}

for(const missing of [false,true]) test(`Quality reports a sign-in still in use with ${missing?'access withdrawn':'the choice off'}`,async t=>{
  const b=background(),p=page();t.after(()=>p.dom.window.close());
  b.local.signIn=true;b.setJar(signinJar);b.setResponse({...signinStatus,signedIn:true});
  const q=await signinQuality(b,p);
  if(missing) b.apis.delete('cookies');
  else {
    // An Off the player was too busy to answer: owed, and asked again.
    b.setResponse({ok:false,busy:true,error:'Player busy.'});q.row().click();await settle();
    assert.equal(q.row().getAttribute('aria-checked'),'true');assert.equal(q.row().disabled,false);
    assert.match(q.row().textContent,/Still in use/);assert.equal(q.row().title,STILL_IN_USE);
    b.apis.add('cookies');
  }
  b.setResponse({...signinStatus,signedIn:true});await q.poll();
  assert.equal(q.row().getAttribute('aria-checked'),'true');assert.equal(q.row().disabled,false);
  assert.match(q.row().textContent,/Still in use/);
  assert.equal(q.row().title,STILL_IN_USE);
});

test('the switch\'s Off names this browser\'s sign-in and is asked once: the access it gives back asks nothing more',async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  b.setResponse({...signinStatus,signedIn:false,signers:true});
  const before=b.writes.length;
  const off=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false,metaRevision:5});await settle();
  assert.deepEqual(offs(b).map(m=>[m.video,m.signer,m.metaRevision]),[['aqz-KE-bpKQ',b.local.signinIds.signIn,5]]);
  assert.equal(off.signedIn,false);assert.notEqual(off.signinIssue?.value,'Still in use');
  // The choice and the Off owed in one write, before the Off goes; then nothing owed.
  assert.deepEqual(b.writes.slice(before).find(w=>'signinOwed' in w),{signIn:false,signinOwed:['signIn']});
  assert.equal(b.local.signIn,false);assert.deepEqual(owed(b),[]);assert.equal(b.alarms.size,0);
  assert.deepEqual(b.removed,['cookies'],'the last kind on gives the access back at the click');
});

const BUSY_OFF={ok:false,busy:true,error:'The desktop player is busy.'};
test('an Off the player is too busy to answer is asked again at the alarm, with no tab, until it does',async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  const reply=BUSY_OFF;b.setResponse(reply);
  const off=await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  assert.equal(off.signinIssue.value,'Still in use');assert.equal(off.signinIssue.tip,STILL_IN_USE);
  assert.deepEqual(owed(b),['signIn']);
  assert.deepEqual({...b.alarms.get('signinOwed')},{periodInMinutes:0.5});
  b.setResponse(m=>m.action==='signin' ? reply : {ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),mode:'detached'});
  b.tabRemoved(1);await settle();
  assert.equal(b.storage.ownerTab,undefined);
  const before=b.messages.length,closed=b.disconnects();
  b.setResponse(reply);b.alarm('signinOwed');await settle();
  // Asked again with no video: a player from before is not asked what it was not asked before.
  assert.deepEqual(offs(b,before).map(m=>[m.video,m.signer]),[[undefined,b.local.signinIds.signIn]]);
  assert.deepEqual(owed(b),['signIn']);assert.equal(b.alarms.size,1);
  assert.equal(b.disconnects(),closed+1,'a connection made only to ask closes again');
  b.setResponse({...signinStatus,signedIn:false,signers:true});b.alarm('signinOwed');await settle();
  assert.deepEqual(owed(b),[]);assert.equal(b.alarms.size,0);
  const asked=b.messages.length;b.alarm('signinOwed');await settle();
  assert.equal(b.messages.length,asked,'nothing more is asked');
});

for(const [why,reply] of [['the player closed',{ok:false,error:'The desktop player is closed. Turn on the switch to start it again.'}],
  ['a player from before, which reads no Off without a video',{ok:false,error:'A video identity is required for playback controls.'}],
  ['it no longer uses the sign-in',{...signinStatus,signedIn:false,signers:true}]])
test(`an Off the host answers where no player of this version takes it, or that it confirms (${why}), is over`,async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  b.setResponse(reply);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  assert.deepEqual(owed(b),[]);assert.equal(b.alarms.size,0);
});

for(const [why,lost] of [['the connection lost',{}],['no host installed, in Chrome',{error:{message:'Specified native messaging host not found.'}}],
  ['no host installed, in Firefox',{error:{message:'No such native application com.luxacris.player'}}]])
test(`an Off no host answered (${why}) stays owed with no alarm, asked again at the next status or start`,async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  b.silence();
  const asked=b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});await settle();
  b.closePort(lost);
  const off=await asked;
  assert.equal(off.signinIssue.value,'Request failed');
  assert.deepEqual(owed(b),['signIn']);assert.equal(b.alarms.size,0,'no alarm: a missing host costs nothing');
  b.silence(false);b.setResponse({...signinStatus,signedIn:false,signers:true});
  const before=b.messages.length;
  await b.send({type:'status'});
  assert.deepEqual(offs(b,before).map(m=>m.signer),[b.local.signinIds.signIn]);
  assert.deepEqual(owed(b),[]);
});

test('an On the player took but answered Busy owes its Off: the tab\'s end asks it, the choice not saved',async()=>{
  const b=background();b.setJar(signinJar);b.setResponse({...signinStatus,playId:'a'.repeat(32)});
  await b.send({type:'connect',url:URL_A});
  b.setResponse(BUSY_OFF);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(b.local.signIn,undefined);assert.deepEqual(owed(b),['signIn']);
  b.setResponse(m=>m.action==='signin' ? {...signinStatus,signedIn:false,signers:true} :
    {...signinStatus,playId:'a'.repeat(32),mode:'detached'});
  const before=b.messages.length;b.tabRemoved(1);await settle();
  assert.deepEqual(offs(b,before).map(m=>m.signer),[b.local.signinIds.signIn]);
  assert.deepEqual(owed(b),[]);
});

test('no video ID is written to the browser profile: an Off, the access taken back, a private window\'s end',async()=>{
  const b=background();b.local.signIn=true;b.local.signInIncognito=true;await signedInTab(b,{incognito:true});
  b.setResponse(m=>m.action==='signin' ? BUSY_OFF : {...signinStatus,signedIn:true,playId:'a'.repeat(32)});
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false},1,URL_A,0,{incognito:true});
  b.local.signInIncognito=true;b.apis.delete('cookies');b.permissionRemoved({permissions:['cookies'],origins:[]});await settle();
  b.tabRemoved(1);await settle();
  assert.ok(offs(b).length>=3);assert.deepEqual(owed(b),['signInIncognito','signIn']);
  assert.equal(JSON.stringify(b.writes).includes('aqz-KE-bpKQ'),false);
});

test('an alarm that finds nothing owed is cleared',async()=>{
  const b=background();await settle();
  b.alarms.set('signinOwed',{periodInMinutes:0.5});b.alarm('signinOwed');await settle();
  assert.equal(b.alarms.size,0);assert.deepEqual(offs(b),[]);
});

test('an Off clears the reason the browser gave for the video',async()=>{
  // The private windows' sign-in on keeps the access, so the row's reason is the browser's own.
  const b=background();b.local.signIn=true;b.local.signInIncognito=true;
  b.setResponse({...signinStatus,playId:'a'.repeat(32)});
  assert.equal((await b.send({type:'connect',url:URL_A})).signinIssue.value,'No account cookies received');
  assert.equal((await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false})).signinIssue,null);
  assert.equal((await b.send({type:'status'})).signinIssue,null);
});

test('an Off owed is asked again as the worker starts, the alarm kept while it stays owed',async()=>{
  const b=background();await settle();
  b.local.signinOwed=['signIn'];b.local.signinIds={signIn:'c'.repeat(32)};
  // The browser's start dropped the alarm; the player is busy.
  b.setResponse({ok:false,busy:true,error:'The desktop player is busy.'});
  b.restart();await settle();
  assert.deepEqual(owed(b),['signIn']);assert.deepEqual({...b.alarms.get('signinOwed')},{periodInMinutes:0.5});
  b.setResponse({...signinStatus,signedIn:false,signers:true});
  b.restart();await settle();
  assert.deepEqual(offs(b).map(m=>[m.video,m.signer]),[[undefined,'c'.repeat(32)],[undefined,'c'.repeat(32)]]);
  assert.deepEqual(owed(b),[]);assert.equal(b.alarms.size,0);
});

test('a private hand-over\'s end asks nothing while the private windows\' sign-in is off',async()=>{
  const b=background();await signedInTab(b,{incognito:true});
  const before=b.messages.length;b.tabRemoved(1);await settle();
  assert.deepEqual(offs(b,before),[]);
});

test('nothing waits between the last consent check and the cookies\' send',async()=>{
  const b=background();await settle();
  b.local.signIn=true;b.setJar(signinJar);b.setResponse({...signinStatus,playId:'a'.repeat(32)});
  // The access taken back at the first storage read after the cookies were read.
  let read=false;b.onCookieRead(()=>{read=true;});
  b.onLocalGet(()=>{if(read) b.apis.delete('cookies');});
  await b.send({type:'connect',url:URL_A});
  const sent=b.messages.findIndex(m=>m.action==='open');
  assert.ok(b.messages[sent].cookies===null || b.grants[sent],'cookies sent after the access was taken back');
});

for(const on of [true,false]) test(`taking the access back with no tab ${on?'asks an Off of each kind, naming no video':'asks nothing with the sign-in already off'}`,
async()=>{
  const b=background();await settle();
  if(on) {b.local.signIn=true;b.local.signInIncognito=true;}
  b.setResponse({...signinStatus,signedIn:false,signers:true});
  b.apis.delete('cookies');b.permissionRemoved({permissions:['cookies'],origins:[]});await settle();
  assert.deepEqual(offs(b).map(m=>[m.video,m.signer]),
    on ? [[undefined,b.local.signinIds.signIn],[undefined,b.local.signinIds.signInIncognito]] : []);
  if(on) {
    assert.equal(b.local.signIn,false);assert.equal(b.local.signInIncognito,false);
    assert.notEqual(b.local.signinIds.signIn,b.local.signinIds.signInIncognito);
  }
  assert.deepEqual(owed(b),[]);
});

for(const end of ['tab closed','left YouTube','switch off','a status that ends it','the player opened its own'])
for(const kind of ['private','ordinary']) test(`${kind==='private'?'a private':'an ordinary'} window's sign-in ${kind==='private'?'ends':'stays'} at its hand-over's end: ${end}`,
async()=>{
  const b=background(),tab=kind==='private' ? {incognito:true} : {incognito:false};
  // Both choices on: the hand-over's own kind decides.
  b.local.signIn=true;b.local.signInIncognito=true;await signedInTab(b,tab);
  const before=b.messages.length;
  b.setResponse({...signinStatus,signedIn:false,signers:true,playId:'a'.repeat(32),mode:'attached'});
  if(end==='tab closed') b.tabRemoved(1);
  else if(end==='left YouTube') b.tabUpdated(1,{url:'https://example.com/'},{id:1,url:'https://example.com/'});
  else if(end==='switch off') await b.send({type:'disconnect'},1,URL_A,0,tab);
  else if(end==='a status that ends it') {
    b.setResponse({ok:false,error:'The desktop player is closed. Turn on the switch to start it again.'});
    await b.send({type:'status'},1,URL_A,0,tab);
  }
  else {
    b.setResponse(m=>m.action==='signin' ? {...signinStatus,signedIn:false,signers:true} :
      {ok:false,released:true,error:'Playing in the desktop player.'});
    await b.send({type:'connect',url:URL_A,fromVideo:'aqz-KE-bpKQ',follow:'a'.repeat(32)},1,URL_A,0,tab);
  }
  await settle();
  assert.equal(b.storage.ownerTab,undefined);assert.equal(b.storage.ownerKey,undefined);
  // A private hand-over's end asks its kind's Off, naming no video; an ordinary window's sign-in lasts until Off or the
  // player's close.
  assert.deepEqual(offs(b,before).map(m=>[m.video,m.signer]),
    kind==='private' ? [[undefined,b.local.signinIds.signInIncognito]] : []);
  assert.deepEqual(owed(b),[]);
});

test('an Off owed ends only when the player takes the open that replaces its file',async()=>{
  const b=background();await settle();
  b.local.signIn=true;b.local.signinOwed=['signIn','signInIncognito'];b.setJar(signinJar);
  for(const refused of [{ok:false,busy:true,error:'The desktop player is busy.'},{ok:false,error:'This video is unavailable.'}]) {
    b.setResponse(refused);await b.send({type:'connect',url:URL_A});
    assert.deepEqual(owed(b),['signIn','signInIncognito'],refused.error);
  }
  // As this version's player does: the reply names the open's own hand-over.
  b.setResponse(m=>({...signinStatus,signedIn:true,signers:true,playId:m.playId || 'a'.repeat(32)}));
  await b.send({type:'connect',url:URL_A});
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).cookies.length,1);
  assert.deepEqual(owed(b),[]);assert.equal(b.alarms.size,0);
});

test('an On ends the Off owed only once the player took it, in the write that saves the choice',async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  b.setResponse({ok:false,busy:true,error:'The desktop player is busy.'});
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:false});
  assert.deepEqual(owed(b),['signIn']);
  b.apis.add('cookies');    // given back by the Off, and allowed again
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(b.local.signIn,false);assert.deepEqual(owed(b),['signIn'],'an On the player did not answer');
  b.setJar([]);b.setResponse({...signinStatus,signedIn:true,signers:true});
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.deepEqual(owed(b),['signIn'],'an On with no account cookies sends nothing');
  b.setJar(signinJar);const before=b.writes.length;
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  // Owed from its send; confirmed, cleared in the write that saves the choice.
  assert.deepEqual(b.writes.slice(before).filter(w=>'signinOwed' in w),
    [{signinOwed:['signIn']},{signIn:true,signinOwed:[]}]);
});

for(const missing of ['the choice off','the access withdrawn']) test(`a status that finds this browser's sign-in in use with ${missing} asks the Off, of a player that says whose it is`,
async()=>{
  const b=background();b.local.signIn=true;await signedInTab(b);
  if(missing==='the choice off') b.local.signIn=false;else b.apis.delete('cookies');
  // A player from before says whether any sign-in is in use: it is not asked (an Off there ends whichever it holds).
  b.setResponse({...signinStatus,signedIn:true});let before=b.messages.length;
  await b.send({type:'status'});
  assert.deepEqual(offs(b,before),[]);
  b.setResponse({...signinStatus,signedIn:true,signers:true});before=b.messages.length;
  await b.send({type:'status'});
  assert.equal(b.messages[before].signer,b.local.signinIds.signIn,'the status names this browser\'s sign-in');
  assert.deepEqual(offs(b,before).map(m=>[m.video,m.signer]),[[undefined,b.local.signinIds.signIn]]);
  b.local.signIn=true;b.apis.add('cookies');const consented=b.messages.length;
  await b.send({type:'status'});
  assert.deepEqual(offs(b,consented),[],'with consent, nothing is asked');
});

test('the signers are made once, one per kind of window, and go with each open, click and status',async()=>{
  const b=background();b.local.signIn=true;b.local.signInIncognito=true;await signedInTab(b);
  const ordinary=b.local.signinIds.signIn;
  assert.match(ordinary,/^[0-9a-f]{32}$/);
  assert.equal(b.messages.find(m=>m.action==='open').signer,ordinary);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(b.messages.at(-1).signer,ordinary);
  await b.send({type:'connect',url:URL_A},1,URL_A,0,{incognito:true});
  const secret=b.local.signinIds.signInIncognito;
  assert.equal(b.messages.filter(m=>m.action==='open').at(-1).signer,secret);assert.notEqual(secret,ordinary);
  b.restart();await settle();
  await b.send({type:'status'},1,URL_A,0,{incognito:false});
  assert.equal(b.messages.at(-1).signer,ordinary,'kept across a worker restart');
});

test('a release and an On name the tab\'s own hand-over; another browser\'s of the same video is left alone',async()=>{
  const b=background(),mine='a'.repeat(32);b.local.signIn=true;await signedInTab(b);
  await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(b.messages.at(-1).playId,mine);
  await b.send({type:'disconnect'});
  assert.deepEqual([b.messages.at(-1).action,b.messages.at(-1).playId],['release',mine]);
  await signedInTab(b);
  // Another browser handed the same video over since: closing this tab neither parks nor releases it.
  b.setResponse({...signinStatus,playId:'b'.repeat(32),mode:'attached',mediaControls:true});
  const before=b.messages.length;b.tabRemoved(1);await settle();
  assert.deepEqual(b.messages.slice(before).map(m=>m.action),['status']);
  await signedInTab(b);
  b.setResponse({...signinStatus,playId:mine,mode:'attached'});
  b.tabRemoved(1);await settle();
  assert.deepEqual([b.messages.at(-1).action,b.messages.at(-1).playId],['release',mine]);
  await signedInTab(b);
  b.setResponse({...signinStatus,error:'Renderer error',playId:mine});
  await b.send({type:'status'});
  assert.deepEqual([b.messages.at(-1).action,b.messages.at(-1).playId],['release',mine]);
});

for(const action of ['open','next video\'s open','On']) test(`the access taken back while the cookies are read: the ${action} sends none`,async()=>{
  const b=background();b.local.signIn=true;b.setJar(signinJar);b.setResponse({...signinStatus,playId:'a'.repeat(32)});
  if(action!=='open') await b.send({type:'connect',url:URL_A});
  b.onCookieRead(()=>b.apis.delete('cookies'));
  const reply=await b.send(action==='open' ? {type:'connect',url:URL_A} : action==='On'
    ? {type:'signin',video:'aqz-KE-bpKQ',value:true}
    : {type:'connect',url:URL_B,fromVideo:'aqz-KE-bpKQ',follow:'a'.repeat(32)},1,action==='On' || action==='open' ? URL_A : URL_B);
  assert.equal(reply.signinIssue.value,'Permission needed');
  if(action==='On') assert.equal(b.messages.some(m=>m.action==='signin'),false);
  else assert.equal(b.messages.at(-1).cookies,null);
});

for(const privateOn of [true,false]) test(`an install or update ${privateOn?'ends':'leaves'} the private windows' sign-in (${privateOn?'on':'off'})`,
async()=>{
  const b=background();await settle();
  b.local.signInIncognito=privateOn;b.setResponse({...signinStatus,signedIn:false,signers:true});
  b.installed('update');await settle();
  assert.deepEqual(offs(b).map(m=>[m.video,m.signer]),privateOn ? [[undefined,b.local.signinIds.signInIncognito]] : []);
});

test('a hand-off position past the 7 days the player takes is sent as their end',async()=>{
  const p=page();
  await settle();
  p.video.currentTime=700000;   // a live stream running for more than a week
  p.el('connect').click();await settle();
  assert.equal(p.calls.find(m=>m.type==='connect').position,604800);
  p.dom.window.close();
});

test('arrow keys open a switch row options and return to the previous page',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  const key=k=>p.w.document.activeElement.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true}));
  p.w.document.querySelector('.ytp-settings-button').click();
  menu.querySelector('[data-setting=post]').click();await settle();
  [...menu.querySelectorAll('.luxacris-toggle-row')].find(b=>b.textContent.includes('Debanding')).focus();
  key('ArrowRight');await settle();
  assert.match(menu.querySelector('button').textContent,/Debanding/);
  assert.match(menu.textContent,/mpv built-in/);
  key('ArrowLeft');
  assert.match(menu.textContent,/Artifact removal/);
  p.dom.window.close();
});

test("the script's own click passes, and a click a page listener makes during it is refused",async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document, menu=d.querySelector('.luxacris-menu');
  d.querySelector('.ytp-settings-button').click();
  menu.querySelector('[data-setting=post]').click();await settle();
  // From here as in a browser: only the events the user makes are trusted (the key below), and
  // a .click() of the page's is not.
  const user=new WeakSet();
  p.w.LuxAcris.trusted=event=>user.has(event);
  let nested=0, kept=null;
  d.addEventListener('click',event=>{
    if(!event.target.closest?.('.luxacris-more')) return;
    nested++;
    kept=event;
    p.el('connect').click();               // the page turns Lux Acris off, inside our click
  },true);
  [...menu.querySelectorAll('.luxacris-toggle-row')].find(b=>b.textContent.includes('Debanding')).focus();
  const sent=()=>p.calls.filter(m=>m.type!=='page').length;     // our click opens a page: it asks for it
  const before=sent();
  const key=new p.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true});
  user.add(key);
  d.activeElement.dispatchEvent(key);
  await settle();
  assert.equal(nested,1,'the page saw our click');
  assert.match(menu.querySelector('button').textContent,/Debanding/,'our own click opened the options');
  assert.equal(p.el('connect').getAttribute('aria-checked'),'true','the page\'s click did not turn it off');
  assert.equal(sent(),before,'nothing was sent');
  // The page kept our click and sends it again later, on the switch: no longer ours, refused.
  p.el('connect').dispatchEvent(kept);await settle();
  assert.equal(p.el('connect').getAttribute('aria-checked'),'true','a replayed click of ours did nothing');
  assert.equal(sent(),before,'nothing was sent');
  p.dom.window.close();
});

test('late menu selections never reopen a dismissed menu',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const menu=p.w.document.querySelector('.luxacris-menu');
  const choose=text=>[...menu.querySelectorAll('button')].find(b=>b.textContent.includes(text)).click();
  p.w.document.querySelector('.ytp-settings-button').click();choose('Post-processing');await settle();
  let finish;p.setHook(msg=>msg.type==='picture'?new Promise(resolve=>finish=resolve):{ok:true});
  choose('Sharpening');await settle();
  p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));
  assert.equal(menu.hidden,true);
  finish({ok:true});await settle();assert.equal(menu.hidden,true);
  p.dom.window.close();
});

test('subtitle choices refresh if extraction metadata arrives with the menu open',async()=>{
  const p=page();await settle();
  const state={ok:true,loaded:true,video:'aqz-KE-bpKQ',subtitle:'no',subtitleMenu:{
    primary:[{id:'no',name:'Off'},{id:null,name:'No subtitles for this video'}],more:[]}};
  p.setResponse(state);p.el('connect').click();await settle();
  p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'c',bubbles:true}));
  const menu=p.w.document.querySelector('.luxacris-menu');
  assert.match(menu.textContent,/No subtitles for this video/);
  const none=[...menu.querySelectorAll('button')].find(b=>/No subtitles/.test(b.textContent));
  assert.equal(none.disabled,true);                                      // a line, not a choice
  p.setResponse({...state,subtitleMenu:{primary:[{id:'no',name:'Off'},{id:2,name:'Russian · Original'}],more:[]}});
  await p.tick();assert.match(menu.textContent,/Russian · Original/);assert.doesNotMatch(menu.textContent,/No subtitles/);
  p.dom.window.close();
});

test('fullscreen controls hide when idle and wake on movement, pause, or an open menu',async()=>{
  const p=page();await settle();
  let idle;const timeout=p.w.setTimeout.bind(p.w);
  p.w.setTimeout=(fn,ms)=>ms===2500?(idle=fn,77):timeout(fn,ms);
  const player=p.w.document.querySelector('#movie_player');player.classList.add('ytp-fullscreen');
  const state={ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',paused:false};
  p.setResponse(state);p.el('connect').click();await settle();
  idle();assert.equal(player.classList.contains('luxacris-controls-idle'),true);
  player.dispatchEvent(new p.w.MouseEvent('pointermove',{clientX:25,clientY:40,bubbles:true}));
  assert.equal(player.classList.contains('luxacris-controls-idle'),false);
  p.w.document.querySelector('.ytp-settings-button').click();idle();
  assert.equal(player.classList.contains('luxacris-controls-idle'),false);
  p.w.document.querySelector('.ytp-settings-button').click();idle();
  assert.equal(player.classList.contains('luxacris-controls-idle'),true);
  p.setResponse({...state,paused:true});await p.tick();idle();
  assert.equal(player.classList.contains('luxacris-controls-idle'),false);
  p.dom.window.close();
});

test('a press on the seek bar seeks once, where it is released, and the bar follows the pointer meanwhile',async()=>{
  const p=page();await settle();
  let finish;p.setHook(msg=>msg.type==='seek'?new Promise(resolve=>finish=resolve):{ok:true,loaded:true,
    video:'aqz-KE-bpKQ',position:42,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const d=p.w.document,bar=d.querySelector('.luxacris-timeline'),thumb=d.querySelector('.luxacris-timeline-thumb');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,buttons:type==='pointerup' ? 0 : 1}));
  const seeks=()=>p.calls.filter(m=>m.type==='seek').map(m=>m.value);
  pointer('pointerdown',10);await settle();
  assert.equal(thumb.style.left,'10%');
  for(let x=11;x<=80;x++) pointer('pointermove',x);
  await settle();
  assert.deepEqual(seeks(),[],'no seek while the button is down');
  assert.equal(thumb.style.left,'80%');
  pointer('pointerup',85);await settle();
  assert.deepEqual(seeks(),[85]);assert.equal(thumb.style.left,'85%');
  finish({ok:true});await settle();
  // A press the browser takes back seeks nowhere and shows the player's time again.
  pointer('pointerdown',20);pointer('pointermove',30);
  pointer('pointercancel',30);await settle();
  assert.deepEqual(seeks(),[85]);assert.equal(thumb.style.left,'85%');
  p.dom.window.close();
});

test('a press on the seek bar is the pressing pointer\'s: any end but its release seeks nowhere',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const d=p.w.document,bar=d.querySelector('.luxacris-timeline'),thumb=d.querySelector('.luxacris-timeline-thumb');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x,init={},target=bar)=>target.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,
    cancelable:true,pointerId:1,buttons:type==='pointerup' ? 0 : 1,...init}));
  const seeks=()=>p.calls.filter(m=>m.type==='seek').map(m=>m.value);
  const captured=new Set();bar.setPointerCapture=id=>captured.add(id);
  const ends={
    // another window took the mouse: the browser takes back the capture it gave the bar
    capture:()=>captured.delete(1) && pointer('lostpointercapture',70),
    blur:()=>p.w.dispatchEvent(new p.w.Event('blur')),
    escape:()=>bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true})),
    // the release was lost: the next move has no button held
    lost:()=>pointer('pointermove',90,{buttons:0},d.querySelector('#like')),
  };
  for(const [name,end] of Object.entries(ends)) {
    pointer('pointerdown',20);pointer('pointermove',70);
    assert.equal(thumb.style.left,'70%',name);
    end();await settle();
    assert.equal(thumb.style.left,'40%',name);
    pointer('pointerup',70);pointer('pointerdown',95,{},d.querySelector('#like'));pointer('pointerup',95,{},d.querySelector('#like'));
    await settle();
    assert.deepEqual(seeks(),[],name);
  }
  // A second finger's release does not end the first finger's press; the first one's does.
  pointer('pointerdown',20,{pointerType:'touch'});pointer('pointerdown',60,{pointerType:'touch',pointerId:2});
  pointer('pointerup',80,{pointerType:'touch',pointerId:2});await settle();
  assert.deepEqual(seeks(),[]);
  pointer('pointerup',30,{pointerType:'touch'});await settle();
  assert.deepEqual(seeks(),[30]);
  // Nor does a second finger's press the browser took back.
  pointer('pointerdown',20,{pointerType:'touch'});pointer('pointerdown',60,{pointerType:'touch',pointerId:2});
  pointer('pointercancel',60,{pointerType:'touch',pointerId:2});pointer('pointerup',40,{pointerType:'touch'});
  await settle();
  assert.deepEqual(seeks(),[30,40]);
  p.dom.window.close();
});

test('a release on the seek bar while the page navigates seeks nowhere and leaves the player\'s time on the bar',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const d=p.w.document,bar=d.querySelector('.luxacris-timeline'),thumb=d.querySelector('.luxacris-timeline-thumb');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const errors=[];p.w.addEventListener('error',event=>{errors.push(event.message);event.preventDefault();});
  const pointer=(type,x)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,buttons:type==='pointerup' ? 0 : 1}));
  pointer('pointerdown',20);pointer('pointermove',70);
  d.dispatchEvent(new p.w.Event('yt-navigate-start'));
  pointer('pointerup',70);await settle();
  d.dispatchEvent(new p.w.Event('yt-navigate-finish'));await p.tick();await settle();
  assert.deepEqual(errors,[]);
  assert.deepEqual(p.calls.filter(m=>m.type==='seek'),[]);
  assert.equal(thumb.style.left,'40%');
  p.dom.window.close();
});

// A press on the seek bar is its playback's: held into the next video (the page moved on and the player follows) or
// into the same video played again, it ends with no seek, and the bar shows the new playback's time.
test('a press on the seek bar held into another playback seeks nowhere',async()=>{
  const p=page();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:false,speed:1};
  p.setResponse(host);p.el('connect').click();await settle();
  const d=p.w.document,bar=d.querySelector('.luxacris-timeline'),thumb=d.querySelector('.luxacris-timeline-thumb');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,buttons:type==='pointerup' ? 0 : 1}));
  const status=async reply=>{p.setResponse(reply);now+=1000;await p.tick();await settle();};
  pointer('pointerdown',10);pointer('pointermove',60);
  d.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_B);
  const next={...host,video:'Ab3_dE5-gH7',position:0,duration:600,paused:true};
  p.setResponse(next);
  d.dispatchEvent(new p.w.Event('yt-navigate-finish'));now+=1000;await p.tick();await settle();
  assert.equal(thumb.style.left,'0%');
  pointer('pointerup',80);await settle();
  await status({...next,position:300,playId:'a'.repeat(32)});
  pointer('pointerdown',10);pointer('pointermove',60);
  await status({...next,position:60,playId:'b'.repeat(32)});
  assert.equal(thumb.style.left,'10%');
  pointer('pointerup',80);await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='seek'),[]);
  p.dom.window.close();
});

// A scrub is the primary button's, as on YouTube's own bar: another button's press and release seek nowhere.
test('a press of another button on the seek bar seeks nowhere',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const bar=p.w.document.querySelector('.luxacris-timeline'),thumb=bar.querySelector('.luxacris-timeline-thumb');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x,init)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,...init}));
  pointer('pointerdown',70,{button:2,buttons:2});pointer('pointermove',80,{buttons:2});
  assert.equal(thumb.style.left,'40%');
  pointer('pointerup',80,{button:2,buttons:0});await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='seek'),[]);
  p.dom.window.close();
});

test('a release where the seek bar has no width left seeks to the time the bar showed last',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const bar=p.w.document.querySelector('.luxacris-timeline');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,buttons:type==='pointerup' ? 0 : 1}));
  pointer('pointerdown',20);pointer('pointermove',70);
  bar.getBoundingClientRect=()=>({left:0,width:0});     // the controls folded away under the pointer
  pointer('pointermove',5);pointer('pointerup',0);await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='seek').map(m=>m.value),[70]);
  p.dom.window.close();
});

test('a release on the seek bar after the video can no longer seek seeks nowhere',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1});
  p.el('connect').click();await settle();
  const bar=p.w.document.querySelector('.luxacris-timeline');
  bar.getBoundingClientRect=()=>({left:0,width:100});
  const pointer=(type,x)=>bar.dispatchEvent(new p.w.PointerEvent(type,{clientX:x,bubbles:true,cancelable:true,
    pointerId:1,buttons:type==='pointerup' ? 0 : 1}));
  pointer('pointerdown',20);pointer('pointermove',70);
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:0,paused:true,speed:1});   // a live stream
  await p.tick();await settle();
  pointer('pointerup',70);await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='seek'),[]);
  p.dom.window.close();
});

// Every request the page's scripts send is one the worker of the same version knows (shared.js, CONTROLS and the
// worker's own): a worker's 'does not know' answer then says only that the worker runs an earlier version.
test('the worker knows every request the page sends',async()=>{
  const sent=new Set();
  for(const name of ['content.js','player-controls.js','seek-preview.js','overlay.js']) {
    const source=read(name);
    for(const m of source.matchAll(/\b(?:send|sendMessage)\(\{\s*type\s*:\s*['"](\w+)['"]/g)) sent.add(m[1]);
    for(const m of source.matchAll(/\b(?:control|latest|apply)\(\s*['"](\w+)['"]/g)) sent.add(m[1]);
  }
  for(const type of ['session','connect','status','overlay','transport','mediaSeek','seek','signin','preference']) assert.ok(sent.has(type),type);
  const shared=vm.createContext({URL});vm.runInContext(read('shared.js'),shared);
  // and the menu's rows, whose requests the player's pages name (test_browser: each is a control of the list)
  for(const type of shared.LuxAcris.CONTROLS) sent.add(type);
  const older=shared.LuxAcris.WORKER_OLDER;
  assert.match(older,/^This extension is older than the version in its folder: click Reload/);
  const b=background();
  await b.send({type:'connect',url:URL_A,position:0});
  assert.equal((await b.send({type:'aNewRequest',video:'aqz-KE-bpKQ'})).error,older);
  // The switch's Off last: it ends the tab's session, and with it what the others reach.
  for(const type of [...[...sent].filter(type=>type!=='disconnect'),'disconnect']) {
    // (the playback location the page asks of the worker, the one value it reads)
    const reply=await b.send({type,video:'aqz-KE-bpKQ',playId:'x',value:type==='preference' ? 'detached' : null});
    assert.notEqual(reply?.error,older,type);
  }
});

// Edge and Chrome keep a worker's code through an update of the extension's folder and a browser restart, while the
// page runs the folder's: a worker of 1.1.0 or before answers what it does not know (the media buttons) in words a
// viewer cannot act on. The page says what to do instead, and does not ask it again at each status.
test('a worker of an earlier version is said once in words that say what to do',async t=>{
  let now=10000;
  const p=page(URL_A,{before:w=>{w.Date.now=()=>now;}});t.after(()=>p.w.close());await settle();
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',duration:300,position:20,paused:false,speed:1,mode:'attached',
    mediaControls:true,mediaButtons:null,playId:'a'.repeat(32)};
  p.setHook(msg=>msg.type==='transport' ? {ok:false,error:'Unknown extension request.'} : {...host});
  p.el('connect').click();await settle();
  const notes=[];
  for(let i=0;i<6;i++) {now+=1200;await p.tick();await settle();notes.push(p.el('note').textContent);}
  assert.ok(notes.every(n=>!/Unknown/.test(n)),notes.join(' | '));
  assert.ok(notes.includes(p.w.LuxAcris.WORKER_OLDER),notes.join(' | '));
  assert.ok(p.calls.filter(m=>m.type==='transport').length<=2,'the refused request is not asked at each status');
  // A player that drops a claim it took is asked again.
  p.setHook(msg=>msg.type==='transport' ? {ok:true} : {...host});
  const asked=p.calls.filter(m=>m.type==='transport').length;
  host.mediaButtons=[];now+=1200;await p.tick();await settle();
  host.mediaButtons=null;now+=1200;await p.tick();await settle();
  assert.equal(p.calls.filter(m=>m.type==='transport').length,asked+1);
});

test('overlay geometry is sent on change with a heartbeat, not on every tick or DOM mutation',async()=>{
  const p=page();await settle();
  try {
    let now=5000;p.w.Date.now=()=>now;
    const doc=p.w.document,player=doc.querySelector('#movie_player');
    let r={left:0,top:0,right:800,bottom:450,width:800,height:450};
    player.getBoundingClientRect=()=>r;
    p.setResponse({ok:true,mode:'attached',loaded:true,video:'aqz-KE-bpKQ',position:1,duration:100,paused:false});
    p.el('connect').click();await settle();
    const frames=()=>p.calls.filter(m=>m.type==='overlay');
    assert.equal(frames().length,1);
    assert.equal(frames()[0].value.visible,true);
    for(let n=0;n<4;n++) {await p.tick();await settle();}
    assert.equal(frames().length,1,'unchanged geometry is not resent every 200 ms');
    for(let n=0;n<20;n++) doc.body.appendChild(doc.createElement('span'));
    await new Promise(resolve=>setTimeout(resolve,40));await settle();
    assert.equal(frames().length,1,'DOM churn alone does not send identical geometry');
    r={...r,width:640,right:640};
    for(let n=0;n<20;n++) doc.body.appendChild(doc.createElement('span'));
    await new Promise(resolve=>setTimeout(resolve,40));await settle();
    assert.equal(frames().length,2,'a burst of mutations yields one coalesced update');
    assert.equal(frames()[1].value.rect.width,640);
    now+=1000;await p.tick();await settle();
    assert.equal(frames().length,3,'heartbeat keeps the native watchdog satisfied');
  } finally {p.dom.window.close();}
});

test('a seekbar click seeks once and drag preview follows the pointer then hides',async()=>{
  const p=page();await settle();
  try {
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:1,duration:100,paused:false});
    p.el('connect').click();await settle();
    const doc=p.w.document,bar=doc.querySelector('.luxacris-timeline'),card=doc.querySelector('.luxacris-preview');
    bar.getBoundingClientRect=()=>({left:0,top:540,width:100,height:16,bottom:556});
    doc.querySelector('#movie_player').getBoundingClientRect=()=>({left:0,top:0,width:100,height:600,bottom:600});
    const fire=(type,x,target=bar)=>target.dispatchEvent(new p.w.MouseEvent(type,{clientX:x,bubbles:true,cancelable:true}));
    fire('pointerdown',30);fire('pointerup',30);fire('click',30);await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='seek').map(m=>m.value),[30]);
    fire('pointerdown',40);await settle();fire('pointermove',60);
    assert.equal(card.hidden,false);assert.equal(doc.querySelector('.luxacris-preview-time').textContent,'1:00');
    fire('pointerup',70,doc.body);await settle();
    assert.equal(card.hidden,true,'releasing outside the bar must not leave a stuck preview');
    assert.equal(p.calls.filter(m=>m.type==='seek').at(-1).value,70);
  } finally {p.dom.window.close();}
});

test('keyboard seeks coalesce, respect live/unknown duration and focused widgets, and map YouTube keys',async()=>{
  const p=page();await settle();
  const now=Date.now();p.w.Date.now=()=>now;   // the live position (LuxAcris.livePosition) stands still
  try {
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:false,speed:1});
    p.el('connect').click();await settle();
    const doc=p.w.document;
    const key=(k,target=doc.body,options={})=>{const e=new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...options});target.dispatchEvent(e);return e;};
    let finish;p.setHook(msg=>msg.type==='seek'?new Promise(resolve=>finish=resolve):{ok:true});
    for(let n=0;n<6;n++) key('ArrowRight');
    assert.deepEqual(p.calls.filter(m=>m.type==='seek').map(m=>m.value),[45]);
    finish({ok:true});await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='seek').map(m=>m.value),[45,70],'held keys send the accumulated target');
    finish({ok:true});await settle();
    p.setHook(null);
    key('5');await settle();assert.equal(p.calls.at(-1).type,'seek');assert.equal(p.calls.at(-1).value,50);
    // AZERTY types & and ( on the 1 and 5 keys without Shift: the key acts as its digit where no
    // key takes the character; not with AltGr (Ctrl+Alt), nor with Ctrl (no Ctrl+1 here), nor for
    // another key typing "&", nor with Shift (US Shift+1 types "!" there).
    assert.equal(key('&',doc.body,{code:'Digit1'}).defaultPrevented,true);await settle();
    assert.equal(p.calls.at(-1).type,'seek');assert.equal(p.calls.at(-1).value,10);
    key('(',doc.body,{code:'Digit5'});await settle();assert.equal(p.calls.at(-1).value,50);
    const seeks=p.calls.filter(m=>m.type==='seek').length;
    assert.equal(key('@',doc.body,{code:'Digit0',ctrlKey:true,altKey:true}).defaultPrevented,false);
    assert.equal(key('&',doc.body,{code:'Digit1',ctrlKey:true}).defaultPrevented,false);
    assert.equal(key('&',doc.body,{code:'Backslash'}).defaultPrevented,false);
    assert.equal(key('!',doc.body,{code:'Digit1',shiftKey:true}).defaultPrevented,false);
    await settle();assert.equal(p.calls.filter(m=>m.type==='seek').length,seeks);
    key('>',doc.body,{shiftKey:true});await settle();assert.equal(p.calls.at(-1).type,'speed');assert.equal(p.calls.at(-1).value,1.25);
    const slider=doc.createElement('div');slider.setAttribute('role','slider');slider.tabIndex=0;doc.body.appendChild(slider);
    assert.equal(key('ArrowRight',slider).defaultPrevented,false,'a focused slider keeps its arrow keys');
    const toggle=p.el('connect'),before=p.calls.filter(m=>m.type==='pause').length;
    key('k',toggle);await settle();
    assert.equal(p.calls.filter(m=>m.type==='pause').length,before+1,'shortcuts still work while the switch has focus');
  } finally {p.dom.window.close();}
  const live=page();await settle();
  live.w.Date.now=()=>now;
  try {
    live.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:0,paused:false});
    live.el('connect').click();await settle();
    live.w.document.body.dispatchEvent(new live.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}));await settle();
    assert.equal(live.calls.findLast(m=>m.type==='seek').value,45,'unknown duration must not clamp a seek to 0');
  } finally {live.dom.window.close();}
});

// Home, then Right 100 ms later, before the next status: 5 s, not the page's old 40 s plus 5. A key the player runs
// moves its target where the page cannot see it; where the way to the player takes steps (the worker's
// `carriesSteps`) a step goes as a step and the reply says where the viewer is going.
test('a step after a key the player ran goes as a step, and its reply moves the bar',async()=>{
  const p=page();await settle();
  const now=Date.now();p.w.Date.now=()=>now;
  const keys={ArrowLeft:'back_5',ArrowRight:'forward_5',Home:'start_over',PageDown:'next_chapter',1:'seek_percent',
    5:'seek_percent'};
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:true,speed:1,keys,
    carriesSteps:true,chapters:[{start:0,end:60,title:'One'},{start:60,end:100,title:'Two'}]};
  try {
    p.setResponse(host);p.el('connect').click();await settle();
    const doc=p.w.document,bar=doc.querySelector('.luxacris-timeline'),thumb=bar.querySelector('.luxacris-timeline-thumb');
    const key=k=>bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true}));   // Home: in the player
    const sent=()=>p.calls.filter(m=>['seek','seekBy','key'].includes(m.type)).map(m=>[m.type,m.value]);
    p.setHook(msg=>msg.type==='seekBy' ? {...host,position:5,seeking:true} : {...host});
    key('Home');await settle();
    key('ArrowRight');await settle();
    key('PageDown');await settle();
    key('ArrowLeft');await settle();
    assert.deepEqual(sent(),[['key','start_over'],['seekBy',5],['key','next_chapter'],['seekBy',-5]]);
    assert.equal(thumb.style.left,'5%','the bar shows the player\'s target');
    // In the seeks' queue a step adds to the page's own seek waiting there.
    let finish;p.setHook(msg=>msg.type==='seek' ? new Promise(resolve=>finish=resolve) : {...host});
    const before=p.calls.length;
    key('5');key('1');key('ArrowRight');
    finish({...host});await settle();
    assert.deepEqual(p.calls.slice(before).filter(m=>m.type.startsWith('seek')).map(m=>[m.type,m.value]),
      [['seek',50],['seek',15]]);
    finish({...host});await settle();
    // Steps waiting add up while they go the same way; one the other way waits as its own, so the player bounds each
    // at the video's ends in order. A chapter and a timestamp link are times in the same queue: each takes the place
    // of a step still waiting.
    p.setHook(msg=>msg.type==='seekBy' ? new Promise(resolve=>finish=resolve) : {...host});
    const steps=p.calls.length,moves=()=>p.calls.slice(steps).filter(m=>m.type.startsWith('seek')).map(m=>[m.type,m.value]);
    key('ArrowRight');key('ArrowRight');key('ArrowRight');key('ArrowLeft');
    for(let n=0;n<3;n++) {finish({...host});await settle();}
    key('ArrowRight');key('ArrowRight');
    doc.querySelector('.luxacris-chapter-button').click();doc.querySelector('[data-chapter="60"]').click();
    finish({...host});await settle();
    assert.deepEqual(moves(),[['seekBy',5],['seekBy',10],['seekBy',-5],['seekBy',5],['seek',60]]);
    key('ArrowRight');key('ArrowRight');
    const link=doc.createElement('a');link.href=URL_A+'&t=30s';doc.body.append(link);link.click();
    finish({...host});await settle();
    assert.deepEqual(moves().slice(5),[['seekBy',5],['seek',30]]);
  } finally {p.dom.window.close();}
});

// While the video plays the page's clock runs on from the last status. A step's reply starts it again from where the
// viewer is going, at the reply's time, and holds it there while the player seeks.
test('while the video plays a step\'s reply sets the page\'s clock: from its time, held while the player seeks',async()=>{
  const p=page();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:false,speed:1,carriesSteps:true};
  try {
    p.setResponse(host);p.el('connect').click();await settle();
    const bar=p.w.document.querySelector('.luxacris-timeline'),shown=()=>Number(bar.getAttribute('aria-valuenow'));
    // No status meanwhile: the bar shows the page's clock alone.
    const step=async reply=>{
      p.setHook(msg=>msg.type==='seekBy' ? {...host,...reply} : msg.type==='status' ? new Promise(()=>{}) : {...host});
      bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}));await settle();
    };
    now+=1500;
    await step({position:46.5,seeking:false});    // a player that landed as it answered
    assert.equal(shown(),46,'from the reply\'s time, not the last status\'s');
    now+=800;p.tick();await settle();     // the tick's status stays unanswered
    assert.equal(shown(),47);
    await step({position:52.5,seeking:true});
    now+=800;p.tick();await settle();
    assert.equal(shown(),52,'held at the target while the player seeks');
  } finally {p.dom.window.close();}
});

// The media keys (the browser's, the system's) step as the page's keys do: after Home, which the player runs, the
// browser's forward goes as a step through the page's seek queue, not as the page's old time plus its offset.
test('a media key\'s step after a key the player ran goes as a step',async t=>{
  const handlers=new Map();
  const p=page(URL_A,{before:w=>{
    Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(name,handler){handlers.set(name,handler);}}});
    w.URL.createObjectURL=()=>'blob:local';w.URL.revokeObjectURL=()=>{};
    w.Audio=class {async play(){this.paused=false;}pause(){this.paused=true;}remove(){}removeAttribute(){}load(){}};
  }});
  t.after(()=>p.w.close());
  const now=Date.now();p.w.Date.now=()=>now;
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),mediaControls:true,tabMedia:true,
    position:40,duration:100,paused:true,speed:1,keys:{Home:'start_over'},carriesSteps:true};
  p.setResponse(host);
  await settle();p.el('connect').click();await settle();await settle();
  const bar=p.w.document.querySelector('.luxacris-timeline'),start=p.calls.length;
  bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Home',bubbles:true,cancelable:true}));await settle();
  handlers.get('seekforward')({});await settle();
  handlers.get('seekbackward')({seekOffset:10});await settle();
  const sent=from=>p.calls.slice(from).filter(m=>/^(key|seek|media)/.test(m.type)).map(m=>[m.type,m.value]);
  assert.deepEqual(sent(start),[['key','start_over'],['seekBy',5],['seekBy',-10]]);
  // A time (seekto) goes in the same queue: it takes the place of a step still waiting, which it would otherwise
  // overtake.
  const before=p.calls.length;
  let finish;p.setHook(msg=>msg.type==='seekBy' ? new Promise(resolve=>finish=resolve) : {...host});
  handlers.get('seekforward')({});handlers.get('seekforward')({});handlers.get('seekto')({seekTime:30});
  finish({...host});await settle();
  assert.deepEqual(sent(before),[['seekBy',5],['seek',30]]);
});

// The page's steps go as steps only where the worker says the way to the player takes them (`carriesSteps`): this
// worker says so for a player whose status says `steps`. The 1.1.0 worker passes the player's status on as it came
// and refuses a step, and the 1.1.0 player refuses one too: under either the page sends its own time, on the video's
// page (a key) and off it (a media key). A page of 1.1.0, which sends only times, reaches a player that takes steps
// as before.
test('the page\'s steps go as steps only where the worker and the player both take them',async t=>{
  // The 1.1.0 worker, as the page meets it: the player's status as it came (no word of its own), a step unknown.
  const released=reply=>async msg=>{
    if(['seekBy','mediaSeekBy'].includes(msg.type)) return {ok:false,error:'Unknown extension request.'};
    const {carriesSteps:_said,...status}=await reply(msg);return status;
  };
  for(const [path,worker,steps] of [['this worker, a player that takes steps',null,true],
    ['this worker, the 1.1.0 player',null,false],['the 1.1.0 worker, a player that takes steps',released,true],
    ['the 1.1.0 worker, the 1.1.0 player',released,false]]) await t.test(path,async t=>{
    const b=background(),handlers=new Map();
    const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),mode:'attached',mediaControls:true,
      position:40,duration:100,paused:true,speed:1,...(steps ? {steps} : {})};
    b.setResponse(msg=>{
      if(msg.action==='seek') host.position=msg.value;
      if(msg.action==='seekBy') host.position+=msg.value;
      return {...host};
    });
    let now=10000;
    const p=page(URL_A,{before:w=>{
      w.Date.now=()=>now;
      Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(name,handler){handlers.set(name,handler);}}});
      w.URL.createObjectURL=()=>'blob:local';w.URL.revokeObjectURL=()=>{};
      w.Audio=class {async play(){this.paused=false;}pause(){this.paused=true;}remove(){}removeAttribute(){}load(){}};
    }});
    t.after(()=>p.w.close());
    const send=msg=>b.send(msg,1,p.w.location.href,0,{url:p.w.location.href});
    p.setHook(worker ? worker(send) : send);
    await settle();p.el('connect').click();await settle();await settle();
    const bar=p.w.document.querySelector('.luxacris-timeline');
    bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}));await settle();
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    const home='https://www.youtube.com/';
    p.w.history.pushState({},'',home);b.tabUpdated(1,{url:home},{id:1,url:home});
    now+=1200;await p.tick();await settle();
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
    handlers.get('seekforward')({});await settle();
    assert.deepEqual(p.calls.filter(m=>/^(seek|mediaSeek)/.test(m.type)).map(m=>[m.type,m.value]),
      steps && !worker ? [['seekBy',5],['mediaSeekBy',5]] : [['seek',45],['mediaSeek',50]]);
    assert.deepEqual(b.messages.filter(m=>/^seek/.test(m.action)).map(m=>[m.action,m.value]),
      steps && !worker ? [['seekBy',5],['seekBy',5]] : [['seek',45],['seek',50]]);
    if(!steps || worker) return;
    const before=b.messages.length;
    assert.equal((await b.send({type:'seek',video:host.video,value:20},1,URL_A,0,{url:URL_A})).ok,true);
    assert.equal((await send({type:'mediaSeek',video:host.video,playId:host.playId,value:30})).ok,true);
    assert.deepEqual(b.messages.slice(before).filter(m=>/^seek/.test(m.action)).map(m=>[m.action,m.value]),
      [['seek',20],['seek',30]]);
  });
});

// Under an earlier worker or player a step goes as the page's clock plus the step: while the video plays the clock
// runs on from the last status, and the time stays within the video.
test('a step to a player that takes only times is the page\'s clock plus the step, within the video',async()=>{
  const p=page();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',position:40,duration:100,paused:false,speed:1};
  try {
    p.setResponse(host);p.el('connect').click();await settle();
    const bar=p.w.document.querySelector('.luxacris-timeline');
    const key=k=>bar.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true}));
    const status=async values=>{p.setResponse({...host,...values});now+=1200;await p.tick();await settle();};
    now+=1500;key('ArrowRight');await settle();      // no status meanwhile: the clock alone, 41.5 s
    await status({position:2,paused:true});key('ArrowLeft');await settle();
    await status({position:98,paused:true});key('ArrowRight');await settle();
    assert.deepEqual(p.calls.filter(m=>/^seek/.test(m.type)).map(m=>[m.type,m.value]),
      [['seek',46.5],['seek',0],['seek',100]]);
  } finally {p.dom.window.close();}
});

// Each hand-over brings its own word on steps: a player that takes them, then one that does not.
test('each hand-over\'s first step goes as its own player takes it',async t=>{
  const p=page();t.after(()=>p.w.close());
  const now=Date.now();p.w.Date.now=()=>now;
  await settle();
  let host;
  p.setHook(msg=>msg.type==='session' ? {ok:true,active:false} : {...host});
  for(const [n,carriesSteps] of [false,true,false].entries()) {
    host={ok:true,loaded:true,video:'aqz-KE-bpKQ',playId:String(n+1).repeat(32),mode:'attached',position:40,
      duration:100,paused:true,speed:1,carriesSteps};
    p.el('connect').click();await settle();
    p.w.document.querySelector('.luxacris-timeline').dispatchEvent(
      new p.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}));await settle();
    const step=p.calls.filter(m=>/^seek/.test(m.type)).at(-1);
    assert.deepEqual([step.type,step.value],carriesSteps ? ['seekBy',5] : ['seek',45],String(n));
    p.el('back').click();await settle();
  }
});

test('volume forwarding ignores muting and preview players and coalesces slider drags',async()=>{
  const p=page();await settle();
  try {
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:1,duration:100,volume:100,muted:false});
    p.el('connect').click();await settle();
    const change=video=>video.dispatchEvent(new p.w.Event('volumechange',{bubbles:true}));
    p.video.volume=1;change(p.video);
    const inline=p.w.document.createElement('video');inline.volume=.2;p.w.document.body.appendChild(inline);change(inline);
    await settle();assert.equal(p.calls.filter(m=>m.type==='volume').length,0);
    let finish;p.setHook(msg=>msg.type==='volume'?new Promise(resolve=>finish=resolve):{ok:true});
    for(const v of [90,80,70,60]) {p.slider.setAttribute('aria-valuenow',String(v));await settle();}
    finish({ok:true});await settle();finish({ok:true});await settle();
    // In the player's scale (LuxAcris.playerVolume): 0.9 is 97, 0.6 is 84.
    assert.deepEqual(p.calls.filter(m=>m.type==='volume').map(m=>m.value),[97,84]);
  } finally {p.dom.window.close();}
});

test('switching off restores YouTube play/mute/fullscreen labels; a picture click closes the menu first',async()=>{
  const p=page();await settle();
  try {
    const doc=p.w.document,play=doc.querySelector('.ytp-play-button'),mute=doc.querySelector('.ytp-mute-button button');
    play.setAttribute('aria-label','Wiedergabe (k)');mute.setAttribute('aria-label','Stummschalten (m)');
    p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:1,duration:100,paused:false,muted:true});
    p.el('connect').click();await settle();
    assert.equal(play.title,'Pause (k)');
    assert.equal(mute.getAttribute('aria-label'),'Stummschalten (m)');
    doc.querySelector('.ytp-settings-button').click();
    const menu=doc.querySelector('.luxacris-menu');assert.equal(menu.hidden,false);
    p.video.dispatchEvent(new p.w.MouseEvent('click',{bubbles:true,cancelable:true}));await settle();
    assert.equal(menu.hidden,true);
    assert.equal(p.calls.filter(m=>m.type==='pause').length,0,'dismissing the menu must not toggle playback');
    p.el('back').click();await settle();
    assert.equal(play.hasAttribute('title'),false);
    assert.equal(play.getAttribute('aria-label'),'Wiedergabe (k)');
    assert.equal(mute.hasAttribute('title'),false);
    assert.equal(mute.getAttribute('aria-label'),'Stummschalten (m)');
  } finally {p.dom.window.close();}
});

test('status polls echo metaRevision and keep cached metadata when the reply omits it',async()=>{
  const p=page();await settle();
  const chapters=[{start:0,end:100,title:'Intro'}];
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,duration:100,metaRevision:7,chapters,subtitleMenu:{tracks:[]}});
  p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:43,duration:100,metaRevision:7});
  now+=2000;await p.tick();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='status').metaRevision,7);
  assert.equal(p.w.document.querySelector('.luxacris-chapter-button').hidden,false);
  assert.match(p.w.document.querySelector('.luxacris-chapter-button').textContent,/Intro/);
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:44,duration:100,metaRevision:8,chapters:[]});
  now+=2000;await p.tick();await settle();
  assert.equal(p.w.document.querySelector('.luxacris-chapter-button').hidden,true);
  p.dom.window.close();
});

test('the worker forwards a valid metaRevision to the native status request',async()=>{
  const b=background();await b.send({type:'connect',url:URL_A});
  b.setResponse({ok:true,video:'aqz-KE-bpKQ',loaded:true});
  await b.send({type:'status',metaRevision:5});
  assert.equal(b.messages.at(-1).metaRevision,5);
  await b.send({type:'status',metaRevision:'x'});
  assert.equal('metaRevision' in b.messages.at(-1),false);
});

test('page keys reach the player first, on any keyboard layout, and Space after a click pauses instead of switching off',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,muted:false,speed:1});
  const toggle=p.el('connect');toggle.click();await settle();
  // A page handler on the document's capture phase that consumes keys (as a site's shortcut
  // manager may) runs after ours: the player's listener is on the window's capture phase.
  let pageSaw=0;
  p.w.document.addEventListener('keydown',e=>{pageSaw++;e.stopImmediatePropagation();},true);
  const key=(k,options={},target=p.w.document.body)=>{const e=new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...options});target.dispatchEvent(e);return e;};
  const count=type=>p.calls.filter(m=>m.type===type).length;
  try {
    assert.equal(key('k').defaultPrevented,true);await settle();
    assert.equal(count('pause'),1);assert.equal(pageSaw,0);
    // A Russian layout types л on the K key and ь on M: YouTube's shortcuts go by the physical key.
    key('л',{code:'KeyK'});await settle();
    assert.equal(count('pause'),2);
    assert.equal(key('ь',{code:'KeyM'}).defaultPrevented,false);await settle();
    assert.equal(pageSaw,1);
    key('Б',{code:'Comma',shiftKey:true});await settle();
    assert.equal(count('speed'),1);
    // The switch was clicked with the mouse and keeps the focus: Space plays/pauses, as on
    // YouTube, and never turns native playback off. The real sequence: pointerdown, focus,
    // click, then the key (:focus-visible is not consulted; Chromium sets it on the key).
    const click=element=>{element.dispatchEvent(new p.w.PointerEvent('pointerdown',{bubbles:true,composed:true}));element.focus();};
    click(toggle);assert.equal(p.w.document.activeElement,toggle);
    assert.equal(key(' ',{},toggle).defaultPrevented,true);await settle();
    assert.equal(count('pause'),3);
    assert.equal(toggle.getAttribute('aria-checked'),'true');
    assert.equal(count('disconnect'),0);
    // Focus moved by the keyboard (Tab away and back) forgets the click: the switch keeps
    // Space and Enter for itself, and each presses it.
    const other=p.w.document.getElementById('like');
    other.focus();toggle.focus();
    assert.equal(key('Enter',{},toggle).defaultPrevented,true);
    await settle();assert.equal(count('pause'),3);
    assert.equal(count('disconnect'),1);assert.equal(toggle.getAttribute('aria-checked'),'false');
    assert.equal(key(' ',{},toggle).defaultPrevented,true);
    await settle();assert.equal(count('pause'),3);
    assert.equal(toggle.getAttribute('aria-checked'),'true');
    // A cached loading status still routes Space to the player, with the switch left on.
    click(toggle);
    p.setResponse({ok:true,loaded:false,loading:true,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,muted:false,speed:1});
    p.w.Date.now=()=>Date.now()+5000;p.tick();await settle();await settle();
    assert.equal(key(' ',{},toggle).defaultPrevented,true);await settle();
    assert.equal(count('pause'),4);assert.equal(count('disconnect'),1);
    // Typing in a field never reaches the player, whatever the layout.
    const field=p.w.document.createElement('input');p.w.document.body.append(field);
    key('л',{code:'KeyK'},field);await settle();
    assert.equal(count('pause'),4);
  } finally {p.dom.window.close();}
});

test('the page clock runs between statuses, stops when paused or buffering, and a renderer restart is said once',async()=>{
  const p=page();await settle();
  let now=100000;p.w.Date.now=()=>now;
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',duration:100,speed:1};
  let status={...base,position:42,paused:false,notice:{id:1,text:'An old restart'}};
  p.setHook(msg=>msg.type==='session'?{ok:true,active:false}:msg.type==='status'||msg.type==='connect'?{...status}:{ok:true});
  try {
    p.el('connect').click();await settle();
    const time=p.w.document.querySelector('.luxacris-time'),note=p.el('note');
    assert.equal(time.textContent,'0:42 / 1:40');
    assert.notEqual(note.textContent,'An old restart','a restart before this connection is not news');
    const at=async(ms,position)=>{now=100000+ms;if(position!==undefined) status={...status,position};p.tick();await settle();await settle();};
    await at(1100,43.1);   // the tick draws the clock before the once-a-second status
    assert.equal(time.textContent,'0:43 / 1:40');
    await at(1900);assert.equal(time.textContent,'0:43 / 1:40');
    await at(2050);assert.equal(time.textContent,'0:44 / 1:40','no status since 1100 ms, yet the clock moved on');
    assert.equal(p.calls.filter(m=>m.type==='status').length,1);
    status={...status,position:44.2,paused:true};
    await at(2200);await at(4000);
    assert.equal(time.textContent,'0:44 / 1:40','paused: the clock stands');
    status={...status,position:44.2,paused:false,buffering:true};
    await at(5000);await at(5900);
    assert.equal(time.textContent,'0:44 / 1:40','buffering: the clock stands');
    status={...status,position:44.2,buffering:false,seeking:true};
    await at(6000);await at(6900);
    assert.equal(time.textContent,'0:44 / 1:40','a seek target the player has not reached stands still');
    status={...status,seeking:false};
    assert.notEqual(note.textContent,'An old restart');
    status={...status,buffering:false,notice:{id:2,text:'The display driver reset at 12:38. The player restarted its video renderer and resumed at 0:44; frames in between were not shown.'}};
    await at(7000);
    assert.match(note.textContent,/^The display driver reset at 12:38/);assert.equal(note.hidden,false);
    note.hidden=true;note.textContent='';
    await at(8100);
    assert.equal(note.textContent,'','the same restart is said once');
  } finally {p.dom.window.close();}
});

test('the page note shows the settings the player cannot save once in view, beside a restart',async()=>{
  let visibility='visible';
  const p=page(URL_A,{before:w=>Object.defineProperty(w.document,'visibilityState',{get:()=>visibility})});await settle();
  let now=100000;p.w.Date.now=()=>now;
  const warning='Your settings are not being saved: Windows could not save them (Access is denied). Changes you make are not kept.';
  const restart='The display driver reset at 12:38. The player restarted its video renderer.';
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',duration:100,speed:1,position:42,paused:false};
  let status={...base,settingsWarning:''};
  p.setHook(msg=>msg.type==='session'?{ok:true,active:false}:msg.type==='status'||msg.type==='connect'?{...status}:{ok:true});
  try {
    p.el('connect').click();await settle();
    const note=p.el('note');
    const at=async ms=>{now=100000+ms;p.tick();await settle();await settle();};
    note.hidden=true;note.textContent='';
    await at(1100);
    assert.equal(note.textContent,'','saved: nothing to say');
    status={...base,settingsWarning:warning};
    visibility='hidden';                    // the tab left as the refusal comes: not seen there
    await at(2200);
    note.hidden=true;note.textContent='';visibility='visible';
    await at(3300);
    assert.equal(note.textContent,warning,'shown once the page is in view');assert.equal(note.hidden,false);
    note.hidden=true;note.textContent='';
    await at(4400);
    assert.equal(note.textContent,'','shown once');
    const more=`${warning} A change to the update and new-version checks was not saved, so it is not kept: a write to it failed.`;
    status={...base,settingsWarning:more,notice:{id:1,text:restart}};
    await at(5500);
    assert.equal(note.textContent,`${restart} ${more}`,'a new warning, beside a restart');
    const player=p.w.document.querySelector('#movie_player'),again=`${more} Presets are not being saved.`;
    status={...base,settingsWarning:again};
    player.remove();                        // the page's player not there yet: not seen
    await at(6600);
    p.w.document.body.prepend(player);note.hidden=true;note.textContent='';
    await at(7700);
    assert.equal(note.textContent,again,'shown once the player is there');
  } finally {p.dom.window.close();}
});

// Parity: a host that sends 'menu' gets its Post-processing pages
// rendered from it: every row of the player's own gear menu, in its order, with its values,
// statuses and tooltips. tests/fixtures/menu_pages.json is what the player sends today
// (tests/test_youtube_parity.py keeps it up to date).
const MODEL=JSON.parse(fs.readFileSync('tests/fixtures/menu_pages.json','utf8'));
function modelPage(menu={...MODEL}, options={}) {
  const p=page(URL_A,options);
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{artifacts:true,deband:true},pictureSummary:'Restore · Deband',menu});
  return p;
}
const shown=d=>[...d.querySelectorAll('.luxacris-menu > *')].slice(1).map(e=>
  e.classList.contains('luxacris-bands') ? {bands:e.getAttribute('aria-label')} :
  e.classList.contains('luxacris-section') || e.classList.contains('luxacris-page-note') ?
  {text:e.textContent} : {title:e.querySelector('.luxacris-name').textContent,value:e.querySelector('.luxacris-value').textContent});
// What shown() reads for a model row: a note starts with its kind's word; the bands are one picture.
const modelRow=r=>r.kind==='bands' ? {bands:r.bands.map(b=>`${b.title}: ${b.chain}`).join(', ')} :
  r.kind==='note' ? {text:(r.tone==='info' ? 'Note: ' : r.tone==='warning' ? 'Warning: ' : '')+r.text} :
  ['section','status'].includes(r.kind) ? {text:r.text} : {title:r.title,value:r.value || ''};
// A player's page shows once the player's reply to the page's request has come (one settle).
const openPost=async d=>{d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();await settle();};
const rowNamed=(d,title)=>d.querySelector(`.luxacris-menu [data-row="${title}"]`);

test('every Post-processing page renders exactly the rows the player sends',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);
  for(const [id,entry] of Object.entries(MODEL)) {
    if(entry.parent==='subtitles') continue;     // Subtitle delay: its own test below
    if(entry.action==='display') continue;       // HDR output: from the main page, below
    if(entry.action==='audio') continue;         // Audio: from the main page, below
    if(['speed','view','key'].includes(entry.action)) continue;   // Playback speed, Picture size, Screenshots: below
    if(id!=='post') {
      // Reached the way a user reaches it: from Post-processing, the row or chevron of each page on
      // the way (the Rescale pipeline's pages are one more step down).
      const path=[];for(let at=id;at!=='post';at=MODEL[at].parent) path.unshift(at);
      for(const step of path) {
        const opener=MODEL[MODEL[step].parent].rows.find(r=>r.page===step);
        assert.ok(opener,`${step} is reachable from ${MODEL[step].parent}`);
        const el=rowNamed(d,opener.title);
        (el.querySelector('.luxacris-more') || el).click();await settle();
      }
    }
    assert.equal(d.querySelector('.luxacris-menu .luxacris-row .luxacris-name').textContent,entry.title);
    assert.deepEqual(shown(d),entry.rows.map(modelRow),id);
    for(const r of entry.rows.filter(r=>r.kind==='choice' || r.kind==='toggle'))
      assert.equal((rowNamed(d,r.title).querySelector('.luxacris-toggle-row') || rowNamed(d,r.title)).disabled,r.enabled===false,`${id}: ${r.title} can be chosen`);
    for(const r of entry.rows.filter(r=>r.tip)) {
      const el=rowNamed(d,r.title);
      assert.equal((el.querySelector('.luxacris-toggle-row') || el).title,r.tip,`${id}: ${r.title} tooltip`);
    }
    for(const r of entry.rows.filter(r=>r.kind==='choice' || r.kind==='toggle')) {
      const el=rowNamed(d,r.title);
      assert.equal((el.querySelector('.luxacris-toggle-row') || el).getAttribute('aria-checked'),String(!!r.checked),`${id}: ${r.title}`);
    }
    while(d.querySelector('.luxacris-menu .luxacris-name').textContent!=='Post-processing') {
      const at=d.querySelector('.luxacris-menu .luxacris-name').textContent;
      d.querySelector('.luxacris-menu .luxacris-row').click();
      assert.notEqual(d.querySelector('.luxacris-menu .luxacris-name').textContent,at,'Back leaves the page');
    }
  }
  p.dom.window.close();
});

test('Playback speed is the player\'s page: the inline control\'s steps as one slider, a pick sends the speed',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="speed"]').click();await settle();
  const [row]=MODEL.speed.rows;
  assert.equal(d.querySelector('.luxacris-menu .luxacris-row .luxacris-name').textContent,'Playback speed');
  assert.deepEqual(shown(d),[{title:row.title,value:row.value}]);
  assert.deepEqual([...d.querySelectorAll('.luxacris-step-labels span')].map(s=>s.textContent).filter(Boolean),
    ['0.25','0.5','1','1.5','2','4']);
  const range=d.querySelector('.luxacris-menu .luxacris-step-range');
  assert.equal(range.max,String(row.steps.length-1));
  range.value=String(row.steps.findIndex(s=>s.change===1.5));
  range.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();
  assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['speed',1.5]);
  p.dom.window.close();
  // A host without the page (an older player): the menu's own list.
  const old=page(URL_A,{older:true});await settle();
  old.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',speed:1});old.el('connect').click();await settle();
  const od=old.w.document;
  od.querySelector('.ytp-settings-button').click();od.querySelector('[data-setting="speed"]').click();await settle();
  assert.equal(od.querySelector('.luxacris-menu .luxacris-step-range'),null);
  assert.ok(shown(od).some(r=>r.title==='Normal'));
  old.dom.window.close();
});

test('Picture size is a main-page row while the player sends it, and its pages change the picture with the view action',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  const settings=[...d.querySelectorAll('.luxacris-menu [data-setting]')].map(e=>e.dataset.setting);
  assert.deepEqual(settings.slice(settings.indexOf('quality'),settings.indexOf('quality')+4),['quality','view','shots','display']);
  const row=d.querySelector('[data-setting="view"]');
  assert.equal(row.querySelector('.luxacris-name').textContent,'Picture size');
  assert.equal(row.querySelector('.luxacris-value').textContent,MODEL.view.value);
  assert.match(row.querySelector('.luxacris-icon img').src,/icons\/aspect-ratio\.png$/);
  row.click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-row .luxacris-name').textContent,'Picture size');
  assert.deepEqual(shown(d),MODEL.view.rows.map(modelRow));
  rowNamed(d,'Fill').click();await settle();
  assert.deepEqual([p.calls.at(-1).type,JSON.parse(JSON.stringify(p.calls.at(-1).value))],['view',{mode:'fill'}]);
  rowNamed(d,'Zoom in').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.at(-1).value)),{zoom:1});
  rowNamed(d,'Aspect ratio').click();await settle();
  assert.deepEqual(shown(d),MODEL.aspect.rows.map(modelRow));
  rowNamed(d,'4:3').click();await settle();
  assert.deepEqual([p.calls.at(-1).type,JSON.parse(JSON.stringify(p.calls.at(-1).value))],['view',{aspect:'4:3'}]);
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Picture size','back on Picture size');
  p.dom.window.close();
});

test('Screenshots is a main-page row while the player sends it: its three shots, each with its key, take one',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  const entry=d.querySelector('[data-setting="shots"]');
  assert.equal(entry.querySelector('.luxacris-name').textContent,'Screenshots');
  assert.equal(entry.querySelector('.luxacris-value').textContent,MODEL.shots.value);
  assert.match(entry.querySelector('.luxacris-icon img').src,/icons\/camera-outline\.png$/);
  entry.click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-row .luxacris-name').textContent,'Screenshots');
  assert.deepEqual(shown(d),MODEL.shots.rows.map(modelRow));
  rowNamed(d,'Screenshot without subtitles').click();await settle();
  assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key','screenshot_plain']);
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Screenshots','the page stays');
  p.dom.window.close();
});

test('in Edge the Screenshots page names no Ctrl+Shift+S, which Edge keeps; its row still takes the shot',async()=>{
  const EDGE='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0';
  const p=modelPage({...MODEL},{userAgent:EDGE});await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  d.querySelector('[data-setting="shots"]').click();await settle();
  assert.deepEqual(shown(d),MODEL.shots.rows.map(modelRow).map(r=>({...r,value:r.value==='Ctrl+Shift+S' ? '' : r.value})));
  assert.ok(MODEL.shots.rows.some(item=>item.value==='Ctrl+Shift+S'),'the player names it');
  rowNamed(d,'Screenshot without subtitles').click();await settle();
  assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key','screenshot_plain']);
  p.dom.window.close();
});

test('the page clock switch sends the display setting and Match explains the playback location',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;await openPost(d);rowNamed(d,'Motion').querySelector('.luxacris-more').click();await settle();
  const match=rowNamed(d,'Match the display to the video').querySelector('button');
  assert.ok(match.disabled && match.title.includes('Playback location → Detached window'));
  rowNamed(d,'Sync video to the display').querySelector('button').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='display').value)),{sync:false});
  p.dom.window.close();
});

// Presets: their pages are not in the status's menu; each is asked for when it shows (the
// 'page' request), and a command's reply brings the page shown after it.
test('a presets page is fetched when it shows and its commands bring the next page',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  const presets=(changed)=>({title:'Preset',parent:'post',action:'preset',rows:[
    {kind:'section',text:changed ? 'In effect: Defaults · changed: Debanding: Off (preset On)' : 'In effect: Defaults'},
    {kind:'choice',title:'Defaults',checked:true,value:changed ? 'changed' : '',change:{op:'choose',id:'defaults'},
     next:'presets'},
    ...(changed ? [{kind:'choice',title:'Save to preset',value:'Defaults',change:{op:'save'},next:'presets'}] : []),
    {kind:'link',title:'Step-down ladder',value:'As shipped',page:'fit_ladder'}]});
  let changed=true;
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',compare:false,picture:{}};
  p.setHook(msg=>msg.type==='page' && msg.value==='presets' ? {...base,pages:{presets:presets(changed)}} :
    msg.type==='preset' ? (changed=false,{...base,pages:{[msg.value.page]:presets(changed)}}) : {...base});
  await openPost(d);
  assert.ok(MODEL.post.rows.find(r=>r.title==='Preset' && r.page==='presets'),'the Post-processing row leads to it');
  assert.ok(!MODEL.presets,'fetched, not in the status');
  rowNamed(d,'Preset').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='page').value,'presets');
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Preset');
  assert.deepEqual(shown(d),presets(true).rows.map(modelRow));
  rowNamed(d,'Save to preset').click();await settle();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='preset').value)),{change:{op:'save'},page:'presets'});
  assert.deepEqual(shown(d),presets(false).rows.map(modelRow),'the reply re-renders the page');
  d.querySelector('.luxacris-menu .luxacris-row').click();     // Back: Post-processing
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Post-processing');
  p.dom.window.close();
});

// The player's pages come one at a time (player_ui.menu_page): asked for when one opens, drawn from the copy
// held only while every reply says it is the player's, and kept current while it shows by every request,
// which names the page and the revision held.
test('a player page comes when it opens, is drawn from the copy held only while it is current, and follows the player',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  const names=()=>[...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent);
  const asks=()=>p.calls.filter(m=>m.type==='page').length;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();
  assert.deepEqual(names(),['Post-processing','…'],'not held yet: a placeholder until the reply');
  const asked=p.calls.findLast(m=>m.type==='page');
  assert.deepEqual([asked.value,asked.page,'pageRevision' in asked],['post','post',false]);
  await settle();
  assert.deepEqual(shown(d),MODEL.post.rows.map(modelRow),'the reply shows it');
  d.querySelector('.ytp-settings-button').click();
  now+=2000;await p.tick();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='status').page,null,'a closed menu names no page');
  // Nothing changed: drawn at once, nothing asked for.
  let before=asks();
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();
  assert.deepEqual(shown(d),MODEL.post.rows.map(modelRow),'held and current: shown at once');
  assert.equal(asks(),before);
  d.querySelector('.ytp-settings-button').click();
  // Changed while closed (in the window, by a key, by Auto, another video): the status says so, and the copy
  // held is not drawn: '…' until the player's page comes.
  const later={...MODEL,post:{...MODEL.post,rows:MODEL.post.rows.map(r=>r.title==='Motion' ? {...r,value:'set in the window'} : r)}};
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'x',menu:later});
  now+=2000;await p.tick();await settle();
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();
  assert.deepEqual(names(),['Post-processing','…'],'the copy held is old: not drawn');
  const again=p.calls.findLast(m=>m.type==='page');
  assert.ok(Number.isInteger(again.pageRevision),'asked for with the revision held');
  await settle();
  assert.equal(rowNamed(d,'Motion').querySelector('.luxacris-value').textContent,'set in the window');
  // While it shows, the status names it and brings a change made elsewhere.
  const still={...later,post:{...later.post,rows:later.post.rows.map(r=>r.title==='Motion' ? {...r,value:'set by Auto'} : r)}};
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:44,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'y',menu:still});
  const focused=rowNamed(d,'Rescale').querySelector('.luxacris-toggle-row');focused.focus();
  before=asks();
  now+=2000;await p.tick();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='status').page,'post');
  assert.equal(rowNamed(d,'Motion').querySelector('.luxacris-value').textContent,'set by Auto');
  assert.equal(d.activeElement.querySelector('.luxacris-name').textContent,'Rescale','focus kept');
  assert.equal(asks(),before,'drawn again from the reply: nothing asked for');
  // A change from a page names the page shown after it (Sharpening's choices return to Post-processing).
  rowNamed(d,'Sharpening').querySelector('.luxacris-more').click();await settle();
  before=asks();
  rowNamed(d,'High').click();await settle();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='picture').page,'post');
  assert.equal(asks(),before,'the change\'s reply brought it: nothing asked for');
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Post-processing');
  p.dom.window.close();
});

test('a page held for one video is not drawn for the next, nor made current by a reply that comes late for the first',async()=>{
  const status=(video,on)=>({ok:true,loaded:true,loading:false,video,position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',keys:{x:'subtitles_later'},
    menu:{...MODEL,post:{...MODEL.post,rows:MODEL.post.rows.map(r=>r.title==='Sharpening' ?
      {...r,checked:on,value:on ? 'On' : 'Off',change:{sharpen:!on}} : r)}}});
  const p=page();p.setResponse(status('aqz-KE-bpKQ',true));await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  const sharpening=()=>rowNamed(d,'Sharpening')?.querySelector('.luxacris-toggle-row').getAttribute('aria-checked');
  await openPost(d);
  assert.equal(sharpening(),'true');
  d.querySelector('.ytp-settings-button').click();
  // A key whose reply comes after the playback moved to the next video.
  let late;
  p.setHook(msg=>msg.type==='key' ? new Promise(resolve=>late=resolve) : status('Ab3_dE5-gH7',false));
  pressOn(p)('x');await settle();
  p.w.history.pushState({},'',URL_B);await p.tick();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='connect').url,URL_B);
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();
  assert.deepEqual([...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent),['Post-processing','…'],
    'the copy held is the first video\'s: not drawn');
  await settle();
  assert.equal(sharpening(),'false');
  d.querySelector('.ytp-settings-button').click();
  late(status('aqz-KE-bpKQ',true));await settle();
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();
  assert.equal(sharpening(),'false','the late reply makes nothing of the first video current');
  rowNamed(d,'Sharpening').querySelector('.luxacris-toggle-row').click();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{sharpen:true});
  p.dom.window.close();
});

test('an open presets page follows a change of a row\'s target alone, and the row then sends the new one',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  const presets=id=>({title:'Preset',parent:'post',action:'preset',
    rows:[{kind:'choice',title:'Cinema',change:{op:'choose',id},next:'presets'}]});
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},menu:{...MODEL}};
  p.setResponse({...base,pages:{presets:presets('p1')}});
  await openPost(d);rowNamed(d,'Preset').click();await settle();
  // In the player Cinema is now another preset of the same name: the status brings the page.
  p.setResponse({...base,pages:{presets:presets('p2')}});
  now+=2000;await p.tick();await settle();
  rowNamed(d,'Cinema').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='preset').value)),
    {change:{op:'choose',id:'p2'},page:'presets'});
  p.dom.window.close();
});

test('a page opened before its copy comes takes its heading and Back from the row that opened it',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openDisplay(d);
  let release;p.setHook(msg=>msg.type==='page' ? new Promise(resolve=>release=resolve) : null);
  rowNamed(d,'Tone curve').click();
  assert.deepEqual([...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent),['Tone curve','…']);
  d.querySelector('.luxacris-menu .luxacris-row').click();      // Back, before the reply
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'HDR output');
  release({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:{...MODEL}});await settle();
  // A switch row's chevron the same: Motion, from Post-processing.
  p.setHook(null);
  d.querySelector('.luxacris-menu .luxacris-row').click();
  d.querySelector('[data-setting="post"]').click();await settle();
  p.setHook(msg=>msg.type==='page' ? new Promise(resolve=>release=resolve) : null);
  rowNamed(d,'Motion').querySelector('.luxacris-more').click();
  assert.deepEqual([...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent),['Motion','…']);
  d.querySelector('.luxacris-menu .luxacris-row').click();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Post-processing');
  release({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:{...MODEL}});await settle();
  p.dom.window.close();
});

test('an older host: its status shows the pages, only its presets pages are asked for, a presets command names its page in its value',async()=>{
  const p=page(URL_A,{older:true});
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},menu:{...MODEL}});
  await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  assert.equal(d.querySelector('[data-setting="display"] .luxacris-value').textContent,MODEL.display.value,'HDR output: its page says');
  d.querySelector('[data-setting="subtitle"]').click();
  assert.equal(rowNamed(d,'Subtitle delay').querySelector('.luxacris-value').textContent,MODEL.sub_delay.value);
  d.querySelector('.luxacris-menu .luxacris-row').click();d.querySelector('[data-setting="post"]').click();
  assert.deepEqual(shown(d),MODEL.post.rows.map(modelRow),'from its status, at once');
  await settle();
  assert.equal(p.calls.filter(m=>m.type==='page').length,0,'nothing asked for');
  const presets={title:'Preset',parent:'post',action:'preset',rows:[
    {kind:'choice',title:'Save to preset',value:'Defaults',change:{op:'save'},next:'presets'},
    {kind:'choice',title:'Defaults',checked:true,change:{op:'choose',id:'defaults'}},
    {kind:'link',title:'Step-down ladder',value:'As shipped',page:'fit_ladder'}]};
  p.setHook(msg=>['page','preset'].includes(msg.type) ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},pages:{presets}} : null);
  rowNamed(d,'Preset').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='page').value,'presets');
  rowNamed(d,'Save to preset').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='preset').value)),{change:{op:'save'},page:'presets'});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Preset');
  rowNamed(d,'Step-down ladder').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='page').value,'fit_ladder','the ladder pages too');
  d.querySelector('.luxacris-menu .luxacris-row').click();await settle();     // Back: the page the row was on
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Preset');
  rowNamed(d,'Defaults').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='preset').value)),
    {change:{op:'choose',id:'defaults'},page:null},'shown after it: Post-processing, which an older host gives in its status');
  p.dom.window.close();
});

test('a click or key a page script makes does nothing: the switch, the sign-in, deleting a preset, a row, keys and links',async()=>{
  // The real check: jsdom's events, like a page script's, are not isTrusted; the browser's are.
  const q=page();
  assert.equal(q.browserTrusted(new q.w.MouseEvent('click')),false);
  assert.equal(q.browserTrusted({isTrusted:true}),true);
  q.dom.window.close();
  const state={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{artifacts:true},quality:0,signedIn:false,qualities:[{value:0,label:'Auto'},{value:1080,label:'1080p'}],
    menu:{...MODEL}};
  const p=page();p.setResponse(state);await settle();
  const d=p.w.document;
  const pageClick=element=>element.dispatchEvent(p.fromPage(new p.w.MouseEvent('click',{bubbles:true,cancelable:true})));
  const pageKey=(element,key)=>element.dispatchEvent(p.fromPage(new p.w.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true})));
  const sent=type=>p.calls.filter(m=>m.type===type).length;
  // The switch: a page script cannot hand the video to the desktop player.
  pageClick(p.el('connect'));await settle();
  assert.equal(sent('connect'),0);
  p.el('connect').click();await settle();
  assert.equal(sent('connect'),1);
  // The gear, the play button, the picture, keys and timestamp links send nothing.
  pageClick(d.querySelector('.ytp-settings-button'));
  assert.equal(d.querySelector('.luxacris-menu').hidden,true);
  pageClick(d.querySelector('.ytp-play-button'));pageClick(d.querySelector('video'));
  pageKey(d.body,'k');pageKey(d.body,'ArrowRight');
  const link=d.createElement('a');link.href=URL_A+'&t=1m15s';link.onclick=e=>e.preventDefault();d.body.append(link);
  const before0=p.calls.length;
  pageClick(link);await settle();
  assert.equal(p.calls.length,before0);
  for(const type of ['pause','seek','key']) assert.equal(sent(type),0,type);
  // Sign-in on the Quality page.
  d.querySelector('.ytp-settings-button').click();
  d.querySelector('[data-setting=quality]').click();
  const signin=()=>[...d.querySelectorAll('.luxacris-toggle-row')].find(b=>b.textContent.includes('Use my browser sign-in'));
  pageClick(signin());await settle();
  assert.equal(sent('signin'),0);
  assert.equal(signin().getAttribute('aria-checked'),'false');
  // Deleting a preset, and a row of the player's own page.
  const presets={title:'Preset',parent:'post',action:'preset',rows:[
    {kind:'choice',title:'Delete Mine',value:'',change:{op:'delete',id:'mine'},next:'presets'}]};
  p.setHook(msg=>msg.type==='page' && msg.value==='presets' ? {...state,pages:{presets}} : msg.type==='session' ? {ok:true,active:false} : {...state});
  d.querySelector('.ytp-settings-button').click();d.querySelector('.ytp-settings-button').click();
  await openPost(d);
  let before=p.calls.length;
  pageClick(rowNamed(d,'Artifact removal'));await settle();
  assert.equal(p.calls.length,before,'a row of the player sends nothing');
  rowNamed(d,'Preset').click();await settle();await settle();
  before=p.calls.length;
  pageClick(rowNamed(d,'Delete Mine'));await settle();
  assert.equal(p.calls.length,before,'nor does deleting a preset');
  rowNamed(d,'Delete Mine').click();await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.findLast(m=>m.type==='preset').value)),
    {change:{op:'delete',id:'mine'},page:'presets'});
  p.dom.window.close();
});

test('a page script cannot press "Play in the desktop player to use GPU settings"',async()=>{
  // The row shows when a menu page opens while the video plays in the page: here the menu stays
  // open while the page leaves for the back/forward cache, then Post-processing is opened.
  const p=page();p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,
    paused:false,speed:1,picture:{artifacts:true},menu:{...MODEL}});await settle();
  const d=p.w.document;
  p.el('connect').click();await settle();
  d.querySelector('.ytp-settings-button').click();
  p.w.dispatchEvent(new p.w.Event('pagehide'));await settle();
  d.querySelector('[data-setting="post"]').click();
  const play=()=>[...d.querySelectorAll('.luxacris-menu .luxacris-row')]
    .find(b=>b.textContent.includes('Play in the desktop player to use GPU settings'));
  assert.ok(play(),'the row shows while the video plays in the page');
  const connects=()=>p.calls.filter(m=>m.type==='connect').length;
  const before=connects();
  play().dispatchEvent(p.fromPage(new p.w.MouseEvent('click',{bubbles:true,cancelable:true})));await settle();
  assert.equal(connects(),before);
  play().click();await settle();
  assert.equal(connects(),before+1);
  p.dom.window.close();
});

test('rows from the player send their own change, and the reply re-renders the page',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);
  const title='Artifact removal';
  const after={...MODEL,post:{...MODEL.post,rows:MODEL.post.rows.map(r=>r.title===title ?
    {...r,checked:false,value:'Off',change:{artifacts:true}} : r)}};
  p.setHook(msg=>msg.type==='picture' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:after} : null);
  const row=rowNamed(d,title).querySelector('.luxacris-toggle-row');
  row.focus();row.click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,MODEL.post.rows.find(r=>r.title===title).change);
  const now=rowNamed(d,title).querySelector('.luxacris-toggle-row');
  assert.equal(now.getAttribute('aria-checked'),'false');
  assert.equal(now.querySelector('.luxacris-value').textContent,'Off');
  assert.equal(d.activeElement,now,'focus stays on the row that was used');
  p.setHook(null);
  // A choice that stays (Dithering) keeps its page; the others return to Post-processing.
  rowNamed(d,'Dithering').click();await settle();
  rowNamed(d,'Error diffusion').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{dither:'Error diffusion'});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Dithering');
  d.querySelector('.luxacris-menu .luxacris-row').click();await settle();     // the host's page changed back meanwhile
  rowNamed(d,'Sharpening').querySelector('.luxacris-more').click();await settle();
  rowNamed(d,'High').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{sharpen:true,sharpener:'High'});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Post-processing');
  const compare=rowNamed(d,'Compare original').querySelector('.luxacris-toggle-row');
  assert.equal(compare.getAttribute('aria-checked'),'false');
  assert.ok(compare.querySelector('.luxacris-switch-track'),'Compare original is a switch: its on-state shows');
  compare.click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='compare').value,true);
  // The Rescale pipeline: Double from is a slider that stays on the page; a choice sends its rescale key
  // and returns to the pipeline page; one that cannot run with the others is a disabled row (it sends nothing).
  rowNamed(d,'Rescale').querySelector('.luxacris-more').click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Rescale pipeline');
  const gate=MODEL.pipeline.rows.find(r=>r.kind==='slider' && r.title==='Double from');
  const range=rowNamed(d,'Double from').querySelector('.luxacris-step-range');
  range.value=String(gate.steps.findIndex(s=>s.title==='2.5×'));
  range.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{rescaleDoubleFrom:2.5});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Rescale pipeline');
  rowNamed(d,'Below 1×').click();await settle();
  const before=p.calls.length;
  assert.ok(rowNamed(d,"Mitchell · mpv's scaler").disabled);
  rowNamed(d,"Mitchell · mpv's scaler").click();await settle();
  assert.equal(p.calls.length,before,'a disabled choice sends nothing');
  // A Double model (Double Stream, opt-in) sends its model and returns to the pipeline page.
  d.querySelector('.luxacris-menu .luxacris-row').click();await settle();
  rowNamed(d,'Double model').click();await settle();
  rowNamed(d,'Double Stream · faster, less faithful').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{rescaleDouble:'double-stream'});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Rescale pipeline');
  p.dom.window.close();
});

// Pictures per second: a short list of steps as one slider (picture_rows' 'slider').
test('a step slider shows its steps, skips a greyed one, and sends a pick by key or on release',async()=>{
  const step=(rate,checked,enabled=true)=>({label:String(rate),title:`${rate} fps`,checked,enabled,
    tip:enabled ? '' : 'Too slow on this GPU at this size',change:{motionRate:rate}});
  const slider={kind:'slider',title:'Pictures per second',value:'120 fps · 5×',tip:'How many pictures',
    steps:[step(40,false),step(60,false,false),step(120,true)]};
  const menu={...MODEL,motion:{...MODEL.motion,rows:MODEL.motion.rows.map(r=>r.kind==='slider' ? slider : r)}};
  const p=modelPage(menu);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Motion').querySelector('.luxacris-more').click();await settle();
  const control=rowNamed(d,'Pictures per second');
  assert.equal(control.title,'How many pictures');
  assert.equal(control.querySelector('.luxacris-value').textContent,'120 fps · 5×');
  const range=control.querySelector('.luxacris-step-range');
  assert.equal(range.value,'2');assert.equal(range.max,'2');
  assert.equal(range.getAttribute('aria-valuetext'),'120 fps');
  const labels=[...control.querySelectorAll('.luxacris-step-labels span')];
  assert.deepEqual(labels.map(l=>l.textContent),['40','60','120']);
  assert.ok('greyed' in labels[1].dataset && !('greyed' in labels[0].dataset));
  p.setHook(msg=>msg.type==='picture' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu} : null);
  // Left from 120: 60 is greyed, 40 is sent; the slider keeps the focus after the page is drawn again
  range.focus();
  range.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{motionRate:40});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Motion','the page stays');
  assert.equal(d.activeElement,rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range'));
  // The mouse: the step under the handle shows while it moves; letting go on a greyed step picks the nearest
  const again=rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  const sent=p.calls.filter(m=>m.type==='picture').length;
  again.value='1';again.dispatchEvent(new p.w.Event('input',{bubbles:true}));
  assert.ok(['40 fps','120 fps'].includes(rowNamed(d,'Pictures per second').querySelector('.luxacris-value').textContent));
  again.value='2';again.dispatchEvent(new p.w.Event('input',{bubbles:true}));
  again.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();
  assert.equal(p.calls.filter(m=>m.type==='picture').length,sent,'the step in effect sends nothing');
  const last=rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  last.value='0';last.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{motionRate:40});
  // A page script's change is not the user's
  const count=p.calls.filter(m=>m.type==='picture').length;
  const page=rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  page.value='0';page.dispatchEvent(p.fromPage(new p.w.Event('change',{bubbles:true})));await settle();
  assert.equal(p.calls.filter(m=>m.type==='picture').length,count);
  p.setHook(null);
  p.dom.window.close();
});

test('a step slider leaves Up, Down and Escape to the menu; with no step in effect Left does nothing',async()=>{
  const step=(rate,checked,enabled=true)=>({label:String(rate),title:`${rate} fps`,checked,enabled,
    tip:enabled ? '' : 'Too slow on this GPU at this size',change:{motionRate:rate}});
  const slider={kind:'slider',title:'Pictures per second',value:'Off · capped at 40 fps',tip:'',
    steps:[step(60,false),step(120,false)]};
  const menu={...MODEL,motion:{...MODEL.motion,rows:MODEL.motion.rows.map(r=>r.kind==='slider' ? slider : r)}};
  const p=modelPage(menu);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Motion').querySelector('.luxacris-more').click();await settle();
  const range=()=>rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  const key=(target,name)=>{const event=new p.w.KeyboardEvent('keydown',{key:name,bubbles:true,cancelable:true});
    target.dispatchEvent(event);return event;};
  p.setHook(msg=>msg.type==='picture' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu} : null);
  const sent=()=>p.calls.filter(m=>m.type==='picture').length;
  const before=sent();
  range().focus();
  assert.ok(key(range(),'ArrowLeft').defaultPrevented);await settle();
  assert.equal(sent(),before,'Left with no step in effect sends nothing');
  // Down and Up move to the next row and back, without moving the slider
  assert.ok(key(range(),'ArrowDown').defaultPrevented);
  assert.notEqual(d.activeElement,range());
  key(d.activeElement,'ArrowUp');
  assert.equal(d.activeElement,range());
  assert.equal(sent(),before);
  // Right takes the lowest step
  key(range(),'ArrowRight');await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{motionRate:60});
  // Escape closes the menu
  range().focus();
  key(range(),'Escape');
  assert.ok(d.querySelector('.luxacris-menu').hidden);
  p.setHook(null);
  p.dom.window.close();
});

test('a live re-render keeps the step slider focused, and waits while its thumb is held',async()=>{
  const step=(rate,checked)=>({label:String(rate),title:`${rate} fps`,checked,enabled:true,tip:'',change:{motionRate:rate}});
  const slider={kind:'slider',title:'Pictures per second',value:'60 fps',tip:'',steps:[step(60,true),step(120,false)]};
  const menu={...MODEL,motion:{...MODEL.motion,rows:MODEL.motion.rows.map(r=>r.kind==='slider' ? slider : r)}};
  const p=modelPage(menu);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Motion').querySelector('.luxacris-more').click();await settle();
  const range=()=>rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  range().focus();
  assert.equal(d.activeElement,range());
  const old=range();
  const later={...menu,motion:{...menu.motion,rows:menu.motion.rows.map(r=>r.kind==='slider' ? {...slider,value:'60 fps · 2×'} : r)}};
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'x',menu:later});
  await p.tick();await settle();
  assert.equal(rowNamed(d,'Pictures per second').querySelector('.luxacris-value').textContent,'60 fps · 2×','re-rendered');
  assert.notEqual(range(),old,'a new element');
  assert.equal(d.activeElement,range(),'focus kept on the slider');
  // While the thumb is held the page is not drawn again; after it is let go, it is
  const now=Date.now()+5000;p.w.Date.now=()=>now;    // the next status poll is due (one a second)
  range().dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  const held=range();
  const again={...later,motion:{...later.motion,rows:later.motion.rows.map(r=>r.kind==='slider' ? {...slider,value:'60 fps · 3×'} : r)}};
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'y',menu:again});
  await p.tick();await settle();
  assert.equal(range(),held,'not drawn again while held');
  p.w.dispatchEvent(new p.w.Event('pointerup'));
  await new Promise(resolve=>setTimeout(resolve,5));await settle();     // drawn at the release, no poll needed
  assert.equal(rowNamed(d,'Pictures per second').querySelector('.luxacris-value').textContent,'60 fps · 3×');
  p.dom.window.close();
});

test('a pick from the step slider shows the new step, not a status from before it',async()=>{
  const step=(rate,checked)=>({label:String(rate),title:`${rate} fps`,checked,enabled:true,tip:'',change:{motionRate:rate}});
  const slider={kind:'slider',title:'Pictures per second',value:'60 fps',tip:'',steps:[step(60,true),step(120,false)]};
  const withSlider=(m,s)=>({...m,motion:{...m.motion,rows:m.motion.rows.map(r=>r.kind==='slider' ? s : r)}});
  const menu=withSlider(MODEL,slider);
  const p=modelPage(menu);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Motion').querySelector('.luxacris-more').click();await settle();
  const range=()=>rowNamed(d,'Pictures per second').querySelector('.luxacris-step-range');
  const val=()=>rowNamed(d,'Pictures per second').querySelector('.luxacris-value').textContent;
  // held; a poll brings a changed page (same step in effect, another value)
  let now=Date.now()+5000;p.w.Date.now=()=>now;
  range().dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  const polled=withSlider(MODEL,{...slider,value:'60 fps · 3x'});
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'y',menu:polled});
  await p.tick();await settle();
  assert.equal(val(),'60 fps','not drawn again while held');
  // the pick's reply comes later (native messaging round trip)
  let reply;const after=withSlider(MODEL,{...slider,value:'120 fps',steps:[step(60,false),step(120,true)]});
  p.setHook(msg=>msg.type==='picture' ? new Promise(r=>{reply=()=>r({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:after});}) : null);
  // release on 120: pointerup, then the range's change (Chrome's order)
  range().value='1';range().dispatchEvent(new p.w.Event('input',{bubbles:true}));
  assert.equal(val(),'120 fps');
  p.w.dispatchEvent(new p.w.Event('pointerup'));
  range().dispatchEvent(new p.w.Event('change',{bubbles:true}));
  assert.equal(val(),'120 fps');assert.deepEqual(p.calls.findLast(m=>m.type==='picture')?.value,{motionRate:120});
  await new Promise(r=>setTimeout(r,5));await settle();
  assert.equal(val(),'120 fps','the reply is awaited');assert.equal(range().value,'1');
  reply();await settle();await settle();await settle();
  assert.equal(val(),'120 fps');assert.equal(range().value,'1');
  p.setHook(null);
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:44,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'z',menu:after});
  now+=1500;await p.tick();await settle();
  assert.equal(val(),'120 fps');assert.equal(range().value,'1');
  p.dom.window.close();
});

test('an open page follows what runs without losing the focused row',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);
  rowNamed(d,'Rescale').querySelector('.luxacris-toggle-row').focus();
  const later={...MODEL,post:{...MODEL.post,rows:MODEL.post.rows.map(r=>r.title==='Rescale' ? {...r,value:'On · Double → Upscale'} : r)}};
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'Double → Upscale',menu:later});
  await p.tick();await settle();
  const row=rowNamed(d,'Rescale').querySelector('.luxacris-toggle-row');
  assert.equal(row.querySelector('.luxacris-value').textContent,'On · Double → Upscale');
  assert.equal(d.activeElement,row);
  p.dom.window.close();
});

// HDR output (display_menu): the same pages as the player's gear menus, reached from the main page.
const noteText=r=>r.kind==='note' && r.tone==='info' ? `Note: ${r.text}` : r.kind==='note' && r.tone==='warning' ? `Warning: ${r.text}` : r.text;
const openDisplay=async d=>{d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="display"]').click();await settle();};

test('every HDR output page renders exactly the rows the player sends',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  const main=[...d.querySelectorAll('.luxacris-menu [data-setting]')].map(e=>e.dataset.setting);
  assert.deepEqual(main,['audio','subtitle','speed','quality','view','shots','display','post','mode'],
    'Audio first, as on the player\'s main page; Picture size and Screenshots after Quality; HDR output before Post-processing');
  const hdr=d.querySelector('[data-setting="display"]');
  assert.equal(hdr.querySelector('.luxacris-name').textContent,'HDR output');
  assert.equal(hdr.querySelector('.luxacris-value').textContent,MODEL.display.value);
  assert.match(hdr.querySelector('.luxacris-icon img').src,/icons\/hdr\.png$/);
  d.querySelector('.ytp-settings-button').click();
  const reach=async id=>{     // the way a user gets there: the main row, then each parent's link
    const path=[];for(let at=id;at!=='display';at=MODEL[at].parent) path.unshift(at);
    await openDisplay(d);
    for(const step of path) {
      const opener=MODEL[MODEL[step].parent].rows.find(r=>r.kind==='link' && r.page===step);
      assert.ok(opener,`${step} is reachable from ${MODEL[step].parent}`);
      rowNamed(d,opener.title).click();await settle();
    }
  };
  const displayPages=Object.entries(MODEL).filter(([,entry])=>entry.action==='display');
  assert.equal(displayPages.length,8);      // the levels are sliders on their pages
  for(const [id,entry] of displayPages) {
    await reach(id);
    assert.equal(d.querySelector('.luxacris-menu .luxacris-row .luxacris-name').textContent,entry.title,id);
    const want=entry.rows.map(r=>['section','note','status'].includes(r.kind) ? {text:noteText(r)} : {title:r.title,value:r.value || ''});
    assert.deepEqual(shown(d),want,id);
    for(const r of entry.rows) {
      if(r.kind==='note' && ['info','warning'].includes(r.tone)) {
        const el=[...d.querySelectorAll('.luxacris-page-note')].find(e=>e.textContent===noteText(r));
        assert.equal(el.dataset.kind,r.tone,`${id}: the note is a ${r.tone}`);
        assert.ok(el.querySelector('.luxacris-note-icon'),`${id}: its icon`);
      }
      if(!r.title) continue;
      const el=rowNamed(d,r.title),button=el.querySelector('.luxacris-toggle-row') || el;
      if(r.tip) assert.equal(button.title,r.tip,`${id}: ${r.title} tooltip`);
      if(r.kind==='choice' || r.kind==='toggle') assert.equal(button.getAttribute('aria-checked'),String(!!r.checked),`${id}: ${r.title}`);
      if(r.kind==='choice') assert.equal(button.disabled,r.enabled===false,`${id}: ${r.title} enabled`);
      if(r.glyph) assert.match(el.querySelector('.luxacris-icon img').src,new RegExp(`icons/${r.glyph}\\.png$`),`${id}: ${r.title} glyph`);
    }
    d.querySelector('.luxacris-menu .luxacris-row').click();     // Back: the parent page
    const back=entry.parent==='main' ? null : MODEL[entry.parent].title;
    if(back) assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,back,`${id}: back`);
    else assert.ok(d.querySelector('[data-setting="display"]'),`${id}: back to the main page`);
    d.querySelector('.ytp-settings-button').click();     // close; reach() opens it again
  }
  p.dom.window.close();
});

// Audio (youtube_audio): the player's Audio and Track pages, reached from the main page's first row.
test('the Audio pages render the rows the player sends, and a track pick sends the audio action and returns to Audio',async()=>{
  const tracks=[{kind:'choice',title:'English (US) original',value:'AAC 2.0 · 129 kb/s',checked:true,change:'en-US',
    next:'audio',enabled:true},{kind:'choice',title:'German',value:'AAC 2.0 · 129 kb/s',change:'de',next:'audio',enabled:true}];
  const audio={...MODEL.audio,value:'English (US) original',rows:[{kind:'status',text:'Now: English (US) original · Opus 2.0 · 48 kHz'},
    {...MODEL.audio.rows[1],value:'English (US) original'}]};
  const p=modelPage({...MODEL,audio,audio_track:{...MODEL.audio_track,rows:tracks}});await settle();
  p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();
  const row=d.querySelector('.luxacris-menu [data-setting]');
  assert.equal(row.dataset.setting,'audio','the first row');
  assert.deepEqual([row.querySelector('.luxacris-name').textContent,row.querySelector('.luxacris-value').textContent],
    ['Audio','English (US) original']);
  assert.match(row.querySelector('.luxacris-icon img').src,/icons\/music-note-outline\.png$/);
  row.click();await settle();
  assert.deepEqual(shown(d),audio.rows.map(modelRow));
  assert.match(rowNamed(d,'Track').querySelector('.luxacris-icon img').src,/icons\/music-note-outline\.png$/);
  rowNamed(d,'Track').click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Track');
  assert.deepEqual(shown(d),tracks.map(modelRow));
  assert.deepEqual(tracks.map(r=>rowNamed(d,r.title).getAttribute('aria-checked')),['true','false']);
  rowNamed(d,'German').click();await settle();await settle();
  const pick=p.calls.findLast(m=>m.type==='audio');
  assert.equal(pick.value,'de');
  await forwardsToHost(pick.type,pick.value);     // and the worker takes it to the player
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Audio','a pick returns to Audio');
  d.querySelector('.luxacris-menu .luxacris-row').click();
  assert.ok(d.querySelector('[data-setting="audio"]'),'Back: the main page');
  p.dom.window.close();
  // A host without the Audio pages (an older player): no Audio row.
  const {audio:_audio,audio_track:_track,...older}=MODEL;
  const o=modelPage(older);await settle();o.el('connect').click();await settle();
  o.w.document.querySelector('.ytp-settings-button').click();
  assert.equal(o.w.document.querySelector('[data-setting="audio"]'),null);
  assert.equal(o.w.document.querySelector('.luxacris-menu [data-setting]').dataset.setting,'subtitle');
  o.dom.window.close();
});

test('the Audio page\'s sound choices send one audio change each and show the page the row names',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  const title=()=>d.querySelector('.luxacris-menu .luxacris-name').textContent;
  const sent=()=>p.calls.findLast(m=>m.type==='audio').value;
  const back=async()=>{d.querySelector('.luxacris-menu .luxacris-row').click();await settle();};
  d.querySelector('.ytp-settings-button').click();
  d.querySelector('[data-setting="audio"]').click();await settle();
  assert.deepEqual(shown(d),MODEL.audio.rows.map(modelRow));
  for(const [row,glyph] of [['Night mode','weather-night'],['Maximum volume','volume-high'],['Output device','speaker'],
                            ['Audio delay','timer-outline']])
    assert.match(rowNamed(d,row).querySelector('.luxacris-icon img').src,new RegExp(`icons/${glyph}\\.png$`),row);
  // Maximum volume: a slider whose pick stays on Audio
  const volume=MODEL.audio.rows.find(r=>r.title==='Maximum volume');
  const range=rowNamed(d,'Maximum volume').querySelector('.luxacris-step-range');
  range.value=String(volume.steps.findIndex(s=>s.title==='150 %'));
  range.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();await settle();
  assert.deepEqual(sent(),{volumeMax:150});
  assert.equal(title(),'Audio');
  // Night mode: a mode stays on its page
  rowNamed(d,'Night mode').click();await settle();
  assert.equal(title(),'Night mode');
  assert.deepEqual(shown(d),MODEL.night.rows.map(modelRow));
  rowNamed(d,'Light').click();await settle();await settle();
  assert.deepEqual(sent(),{night:'light'});
  assert.equal(title(),'Night mode');
  await back();
  // Audio delay: each step and Reset stay on the page; no key is named there (the browser's zoom keys)
  rowNamed(d,'Audio delay').click();await settle();
  assert.deepEqual(shown(d),MODEL.delay.rows.map(modelRow));
  assert.doesNotMatch(d.querySelector('.luxacris-menu').textContent,/Ctrl/);
  rowNamed(d,'+10 ms').click();await settle();await settle();
  assert.deepEqual(sent(),{delay:10});
  rowNamed(d,'Reset').click();await settle();await settle();
  assert.deepEqual(sent(),{delay:'reset'});
  assert.equal(title(),'Audio delay');
  await forwardsToHost('audio',{delay:10});      // and the worker takes it to the player
  await back();
  // Output device: no device named; System default returns to Audio
  rowNamed(d,'Output device').click();await settle();
  assert.deepEqual(shown(d),MODEL.device.rows.map(modelRow));
  rowNamed(d,'System default').click();await settle();await settle();
  assert.deepEqual(sent(),{device:'auto'});
  assert.equal(title(),'Audio');
  p.dom.window.close();
});

test('a settings slider released during navigation cannot change the previous video',async t=>{
  const display={...MODEL.display,rows:MODEL.display.rows.map(row=>row.kind==='slider' ? {...row,repick:true} : row)};
  const p=modelPage({...MODEL,display});t.after(()=>p.w.close());await settle();
  p.el('connect').click();await settle();
  const doc=p.w.document;await openDisplay(doc);
  const range=rowNamed(doc,'Peak brightness').querySelector('.luxacris-step-range');
  range.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  doc.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.dispatchEvent(new p.w.Event('pointerup'));await settle();
  assert.equal(p.calls.some(m=>m.type==='display'),false);
});

test('an HDR output row sends its change with the display action and shows the page it names',async()=>{
  const p=modelPage();await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openDisplay(d);
  rowNamed(d,'Tone curve').click();await settle();
  const hable=MODEL.tone_curve.rows.find(r=>r.title==='Hable');
  rowNamed(d,'Hable').focus();rowNamed(d,'Hable').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='display').value,hable.change);
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Tone curve','a curve stays on its page');
  assert.equal(d.activeElement,rowNamed(d,'Hable'),'focus stays on the row that was used');
  const detect=MODEL.tone_curve.rows.find(r=>r.kind==='toggle');
  rowNamed(d,detect.title).querySelector('.luxacris-toggle-row').click();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='display').value,detect.change);
  d.querySelector('.luxacris-menu .luxacris-row').click();
  // Peak brightness: a slider on the HDR output page; a step sends its change and the page stays
  const peak=MODEL.display.rows.find(r=>r.kind==='slider' && r.title==='Peak brightness');
  assert.deepEqual(peak.steps.map(s=>s.label),['Auto','400','600','800','1000','1500','2000','4000']);
  const pickPeak=()=>{
    const range=rowNamed(d,'Peak brightness').querySelector('.luxacris-step-range');
    range.value=String(peak.steps.findIndex(s=>s.title==='1000 nits'));
    range.dispatchEvent(new p.w.Event('change',{bubbles:true}));
  };
  pickPeak();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='display').value,{peak:1000});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'HDR output','a peak stays on HDR output');
  // The reply re-renders the page with what runs now.
  const after={...MODEL,display:{...MODEL.display,value:'HDR10 · 1000 nits',rows:MODEL.display.rows.map(r=>
    r.title==='Peak brightness' ? {...r,value:'1000 nits',steps:r.steps.map(s=>({...s,checked:s.title==='1000 nits'}))} : r)}};
  p.setHook(msg=>msg.type==='display' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:after} : null);
  pickPeak();await settle();await settle();
  assert.equal(rowNamed(d,'Peak brightness').querySelector('.luxacris-value').textContent,'1000 nits');
  // The step in effect sends nothing; a row that says repick (White level, Expansion peak) sends it too.
  let count=p.calls.filter(m=>m.type==='display').length;
  pickPeak();await settle();await settle();
  assert.equal(p.calls.filter(m=>m.type==='display').length,count);
  const repick={...after,display:{...after.display,rows:after.display.rows.map(r=>r.title==='Peak brightness' ? {...r,repick:true} : r)}};
  p.setHook(msg=>msg.type==='display' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},menu:repick} : null);
  const range=rowNamed(d,'Peak brightness').querySelector('.luxacris-step-range');
  range.value='1';range.dispatchEvent(new p.w.Event('change',{bubbles:true}));await settle();await settle();
  count=p.calls.filter(m=>m.type==='display').length;
  pickPeak();await settle();await settle();
  assert.equal(p.calls.filter(m=>m.type==='display').length,count+1);
  assert.deepEqual(p.calls.findLast(m=>m.type==='display').value,{peak:1000});
  // Enter and Space send it too, and so does a release on it (no change event comes then)
  for(const key of ['Enter',' ']) {
    count=p.calls.filter(m=>m.type==='display').length;
    rowNamed(d,'Peak brightness').querySelector('.luxacris-step-range').dispatchEvent(new p.w.KeyboardEvent('keydown',{key,bubbles:true}));
    await settle();await settle();
    assert.equal(p.calls.filter(m=>m.type==='display').length,count+1,key);
  }
  count=p.calls.filter(m=>m.type==='display').length;
  rowNamed(d,'Peak brightness').querySelector('.luxacris-step-range').dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  p.w.dispatchEvent(new p.w.Event('pointerup'));await settle();await settle();
  assert.equal(p.calls.filter(m=>m.type==='display').length,count+1,'a release on the step in effect');
  p.setHook(null);
  // Output format: Dolby Vision cannot be chosen (no change, disabled), and its tip says why.
  rowNamed(d,'Output format').click();await settle();
  const vision=MODEL.display_mode.rows.find(r=>r.kind==='choice' && r.enabled===false);
  assert.ok(vision && vision.change===null && vision.tip);
  const sent=p.calls.length;
  rowNamed(d,vision.title).click();await settle();
  assert.equal(p.calls.length,sent,'a disabled row sends nothing');
  p.dom.window.close();
});

test('the page keys follow the player\'s key table, and the rest is forwarded with the key action',async()=>{
  const keys={k:'pause',' ':'pause',ArrowLeft:'back_5',ArrowRight:'forward_5',j:'back_10',l:'forward_10',
    'Ctrl+ArrowLeft':'back_60','Ctrl+ArrowRight':'forward_60',Home:'start_over',PageUp:'previous_chapter',
    PageDown:'next_chapter',',':'previous_frame','.':'next_frame',ArrowUp:'volume_up',ArrowDown:'volume_down',
    m:'mute',a:'next_audio',c:'captions',s:'next_subtitles',z:'subtitles_earlier',x:'subtitles_later',b:'compare',
    f:'fullscreen',t:'theater',i:'info','=':'subtitles_larger','+':'subtitles_larger','-':'subtitles_smaller',
    'Shift+ArrowUp':'subtitles_higher','Shift+ArrowDown':'subtitles_lower','[':'speed_down',']':'speed_up',
    Backspace:'speed_reset',w:'picture_size','Ctrl+s':'screenshot','Ctrl+Shift+s':'screenshot_plain',
    'Alt+s':'screenshot_pair'};
  for(let n=0;n<10;n++) keys[n]='seek_percent';
  const p=page();await settle();
  const now=Date.now();p.w.Date.now=()=>now;
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:100,duration:600,paused:false,muted:false,speed:1,
    compare:false,info:false,keys});
  p.el('connect').click();await settle();
  const doc=p.w.document;
  const key=(k,options={})=>{const e=new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...options});doc.body.dispatchEvent(e);return e;};
  try {
    assert.equal(key('ArrowLeft',{ctrlKey:true}).defaultPrevented,true);await settle();
    assert.equal(p.calls.findLast(m=>m.type==='seek').value,40,'Ctrl+Left: back 1 min');
    for(const [k,action] of [['PageDown','next_chapter'],['PageUp','previous_chapter'],[',','previous_frame'],['.','next_frame'],
        ['a','next_audio'],['s','next_subtitles'],['z','subtitles_earlier'],['x','subtitles_later'],['b','compare']]) {
      assert.equal(key(k).defaultPrevented,true,k);await settle();
      assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key',action],k);
    }
    // The local player's speed steps, Picture size and screenshots: the player's window runs them, with its messages.
    for(const [k,options,action] of [['[',{},'speed_down'],[']',{},'speed_up'],['Backspace',{},'speed_reset'],
        ['w',{},'picture_size'],['s',{ctrlKey:true},'screenshot'],['S',{ctrlKey:true,shiftKey:true},'screenshot_plain'],
        ['s',{altKey:true},'screenshot_pair']]) {
      assert.equal(key(k,options).defaultPrevented,true,k);await settle();
      assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key',action],k);
    }
    // [ and ] typed with AltGr (Ctrl and Alt on Windows: German, Swiss, Nordic layouts) are [ and ], as in the window;
    // the same symbol with Ctrl and Alt but no AltGr, and a letter with AltGr's Ctrl+Alt, stay combinations.
    for(const [k,action] of [['[','speed_down'],[']','speed_up']]) {
      assert.equal(key(k,{ctrlKey:true,altKey:true,modifierAltGraph:true}).defaultPrevented,true,k);await settle();
      assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key',action],k);
    }
    const before=p.calls.length;
    assert.equal(key('[',{ctrlKey:true,altKey:true}).defaultPrevented,false,'Ctrl+Alt+[ is not [');
    assert.equal(key('w',{ctrlKey:true,altKey:true,modifierAltGraph:true}).defaultPrevented,false,'a letter keeps Ctrl+Alt');
    assert.equal(key('1',{ctrlKey:true,altKey:true,modifierAltGraph:true}).defaultPrevented,false,'a digit keeps Ctrl+Alt');
    // Typing in a field is the field's: Ctrl+S there is not a screenshot.
    const field=doc.createElement('input');doc.body.appendChild(field);
    const typed=new p.w.KeyboardEvent('keydown',{key:'s',ctrlKey:true,bubbles:true,cancelable:true});
    field.dispatchEvent(typed);field.remove();await settle();
    assert.equal(typed.defaultPrevented,false);assert.equal(p.calls.length,before,'nothing sent');
    // Size and position: YouTube's own caption-size keys (+ / -) size the player's subtitles while it plays.
    for(const [k,options,action] of [['=',{},'subtitles_larger'],['+',{shiftKey:true},'subtitles_larger'],
        ['-',{},'subtitles_smaller'],['ArrowUp',{shiftKey:true},'subtitles_higher'],['ArrowDown',{shiftKey:true},'subtitles_lower']]) {
      assert.equal(key(k,options).defaultPrevented,true,k);await settle();
      assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['key',action],k);
    }
    assert.equal(key('m').defaultPrevented,false);await settle();
    assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['mute',true]);
    key('i');await settle();
    assert.deepEqual([p.calls.at(-1).type,p.calls.at(-1).value],['info',true]);
    const sent=p.calls.length;
    assert.equal(key('ArrowUp').defaultPrevented,false,'volume stays YouTube\'s');
    assert.equal(key('t').defaultPrevented,false,'theater stays YouTube\'s');
    assert.equal(key('l',{ctrlKey:true}).defaultPrevented,false,'a combination outside the table stays the browser\'s');
    assert.equal(key('k',{shiftKey:true}).defaultPrevented,false,'Shift+K is not K');
    await settle();assert.equal(p.calls.length,sent);
  } finally {p.dom.window.close();}
  // A host without the table (older players): the keys the page always had, nothing forwarded.
  const old=page();await settle();
  old.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:100,duration:600,paused:false,muted:false,speed:1,compare:false});
  old.el('connect').click();await settle();
  const oldKey=(k,options={})=>{const e=new old.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...options});old.w.document.body.dispatchEvent(e);return e;};
  try {
    oldKey('b');await settle();
    assert.deepEqual([old.calls.at(-1).type,old.calls.at(-1).value],['compare',true]);
    assert.equal(oldKey('PageDown').defaultPrevented,false);
    assert.equal(oldKey('ArrowLeft',{ctrlKey:true}).defaultPrevented,false);
    assert.equal(old.calls.filter(m=>m.type==='key').length,0);
  } finally {old.dom.window.close();}
});

test('a status that has not carried the pages yet shows a placeholder, never pages of its own',async()=>{
  const p=page(URL_A,{older:true});await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{deband:true,sharpen:true}});
  p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);
  const names=[...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent);
  assert.deepEqual(names,['Post-processing','…']);
  assert.equal(d.querySelectorAll('.luxacris-menu [data-row]').length,0);
  p.dom.window.close();
});

test('Subtitle delay: the Subtitles/CC row opens the player page, and quick steps add up',async()=>{
  const p=modelPage();
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0.2,menu:MODEL});
  await settle();p.el('connect').click();await settle();
  const d=p.w.document,entry=MODEL.sub_delay;
  // The host's reply: the delay it set, and the Subtitle delay row that says it.
  const set=value=>({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},subtitleDelay:value,
    menu:{...MODEL,sub_delay:{...entry,value:`set ${value}`}}});
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  const opener=rowNamed(d,'Subtitle delay');
  assert.equal(opener.querySelector('.luxacris-value').textContent,entry.value);
  // readings in the menu hold their width
  assert.equal(p.w.getComputedStyle(opener.querySelector('.luxacris-value')).fontVariantNumeric,'tabular-nums');
  assert.equal(entry.value,'+200 ms');
  opener.click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Subtitle delay');
  assert.deepEqual(shown(d),entry.rows.map(r=>r.kind==='section' || r.kind==='note' ? {text:r.text} : {title:r.title,value:''}));
  assert.ok(d.querySelector('.luxacris-page-note').textContent.startsWith('Positive values show subtitles later'));
  assert.equal(p.w.getComputedStyle(d.querySelector('.luxacris-section')).fontVariantNumeric,'tabular-nums');
  // The host answers with the delay it set; two presses before any reply still add up.
  p.setHook(msg=>msg.type==='subtitleDelay' ? new Promise(resolve=>setTimeout(()=>resolve(set(msg.value)),5)) : null);
  const plus=[...d.querySelectorAll('.luxacris-menu .luxacris-row')].find(b=>b.querySelector('.luxacris-name').textContent==='+100 ms');
  plus.focus();plus.click();plus.click();
  await new Promise(r=>setTimeout(r,20));await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='subtitleDelay').map(m=>m.value),[0.3,0.4]);
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Subtitle delay','steps stay on the page');
  assert.equal(d.activeElement.querySelector('.luxacris-name').textContent,'+100 ms');
  [...d.querySelectorAll('.luxacris-menu .luxacris-row')].find(b=>b.querySelector('.luxacris-name').textContent==='Reset').click();
  await new Promise(r=>setTimeout(r,20));await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleDelay').value,0);
  p.setHook(null);
  d.querySelector('.luxacris-menu .luxacris-row').click();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Subtitles/CC','Back returns to Subtitles/CC');
  assert.equal(rowNamed(d,'Subtitle delay').querySelector('.luxacris-value').textContent,'set 0','its row as the last reply says');
  p.dom.window.close();
});

test('Subtitle delay: a reply between quick steps does not undo the newer step',async()=>{
  const p=modelPage();
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0.2,menu:MODEL});
  await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  rowNamed(d,'Subtitle delay').click();await settle();
  // The host answers each step with the delay it set; the test decides when each reply lands.
  const replies=[];
  p.setHook(msg=>msg.type==='subtitleDelay' ? new Promise(resolve=>replies.push(()=>resolve({ok:true,loaded:true,
    video:'aqz-KE-bpKQ',compare:false,picture:{},subtitleDelay:msg.value,menu:MODEL}))) : null);
  const plus=()=>[...d.querySelectorAll('.luxacris-menu .luxacris-row')].find(b=>b.querySelector('.luxacris-name').textContent==='+100 ms');
  plus().click();plus().click();
  await settle();
  replies.shift()();await settle();          // the first step's reply (+300 ms) lands
  plus().click();await settle();
  assert.deepEqual(p.calls.filter(m=>m.type==='subtitleDelay').map(m=>m.value),[0.3,0.4,0.5]);
  while(replies.length) {replies.shift()();await settle();}
  plus().click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleDelay').value,0.6,'the last reply leaves the host value');
  replies.shift()();await settle();
  p.setHook(null);
  p.dom.window.close();
});

test('Subtitle delay: a host without the page shows no row, and the extension forwards the action',async()=>{
  const p=page();await settle();
  p.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},subtitle:'no',
    subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]}});
  p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  assert.equal(d.querySelector('.luxacris-menu [data-row="Subtitle delay"]'),null);
  await forwardsToHost('subtitleDelay',0.3);
  p.dom.window.close();
});

test('Size and position: the Subtitles/CC row opens the player page, a pick sends its change and stays, a switch too',async()=>{
  const p=modelPage();
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0,menu:MODEL});
  await settle();p.el('connect').click();await settle();
  const d=p.w.document,entry=MODEL.sub_style;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  const names=[...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent);
  assert.deepEqual(names.slice(-5),['Second subtitles','Size and position','Text style','Subtitle delay','Subtitle mode'],
    'as the player\'s Subtitles page');
  const opener=rowNamed(d,'Size and position');
  assert.equal(opener.querySelector('.luxacris-value').textContent,entry.value);
  assert.match(opener.querySelector('.luxacris-icon img').src,/icons\/format-size\.png$/);
  opener.click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Size and position');
  assert.deepEqual(shown(d),entry.rows.map(modelRow));
  for(const row of entry.rows.filter(r=>r.glyph))
    assert.match(rowNamed(d,row.title).querySelector('.luxacris-icon img').src,new RegExp(`icons/${row.glyph}\\.png$`),row.title);
  // The host's reply: the page and the Subtitles page's row as they are after the change.
  const after={...entry,value:'110 % · in bars'};
  p.setHook(msg=>msg.type==='subtitleStyle' ? {ok:true,loaded:true,video:'aqz-KE-bpKQ',compare:false,picture:{},
    menu:{...MODEL,sub_style:after}} : null);
  rowNamed(d,'Larger').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleStyle').value,'larger','a row sends its change by its name');
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Size and position','a pick stays on the page');
  rowNamed(d,'In black bars').querySelector('button').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleStyle').value,'in_bars');
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Size and position');
  d.querySelector('.luxacris-menu .luxacris-row').click();
  assert.equal(rowNamed(d,'Size and position').querySelector('.luxacris-value').textContent,'110 % · in bars',
    'its row as the last reply says');
  p.dom.window.close();
  // A host without the page (an older player): no row, Subtitle delay still there.
  const {sub_style:_style,...older}=MODEL;
  const o=modelPage(older);await settle();o.el('connect').click();await settle();
  o.w.document.querySelector('.ytp-settings-button').click();o.w.document.querySelector('[data-setting="subtitle"]').click();
  assert.equal(rowNamed(o.w.document,'Size and position'),null);
  assert.ok(rowNamed(o.w.document,'Subtitle delay'));
  o.dom.window.close();
  await forwardsToHost('subtitleStyle','larger');
});

test('Subtitles/CC: the player\'s rows in its order with the slider Brightness in HDR; each page\'s pick sends its change and goes where the row says',async()=>{
  const slider={kind:'slider',title:'Brightness in HDR',value:'203 nits',glyph:'brightness-5',tip:'How bright the white is.',
    steps:[{label:'Windows',title:'Windows SDR white',checked:false,enabled:true,tip:'',change:{sub_white:0}},
      {label:'203',title:'203 nits',checked:true,enabled:true,tip:'Default',change:{sub_white:203}},
      {label:'250',title:'250 nits',checked:false,enabled:true,tip:'',change:{sub_white:250}}]};
  const reply={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0,menu:MODEL,menuRows:{sub_hdr:slider}};
  const p=modelPage();p.setResponse(reply);
  await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  const subtitles=()=>{d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();};
  subtitles();
  const names=[...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent);
  assert.deepEqual(names.slice(-6),['Second subtitles','Size and position','Text style','Subtitle delay','Subtitle mode',
    'Brightness in HDR'],'as the player\'s Subtitles page');
  for(const [title,glyph] of [['Second subtitles','format-vertical-align-top'],['Text style','format-color-text'],
    ['Subtitle mode','translate']]) {
    assert.equal(rowNamed(d,title).querySelector('.luxacris-value').textContent,MODEL[{'Second subtitles':'sub_second',
      'Text style':'sub_text','Subtitle mode':'sub_mode'}[title]].value);
    assert.match(rowNamed(d,title).querySelector('.luxacris-icon img').src,new RegExp(`icons/${glyph}\\.png$`),title);
  }
  // The slider: a step picked goes as an HDR output change, and the page stays
  p.setHook(msg=>msg.type==='display' ? {...reply,menuRows:{sub_hdr:{...slider,value:'250 nits'}}} : null);
  const range=rowNamed(d,'Brightness in HDR').querySelector('.luxacris-step-range');
  assert.equal(range.value,'1');
  range.focus();range.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='display').value,{sub_white:250});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Subtitles/CC','the page stays');
  assert.equal(rowNamed(d,'Brightness in HDR').querySelector('.luxacris-value').textContent,'250 nits');
  p.setHook(null);
  // Text style: a pick stays on its page; Second subtitles and Subtitle mode: a pick returns to Subtitles/CC
  rowNamed(d,'Text style').click();await settle();
  assert.deepEqual(shown(d),MODEL.sub_text.rows.map(modelRow));
  rowNamed(d,'Yellow').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleText').value,'yellow');
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Text style');
  rowNamed(d,'Apply to styled subtitles (ASS)').querySelector('button').click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='subtitleText').value,'ass');
  for(const [page,title,type,value] of [['Second subtitles','Off','secondSubtitles','no'],
    ['Subtitle mode','Always','subtitleMode','always']]) {
    d.querySelector('.ytp-settings-button').click();subtitles();
    rowNamed(d,page).click();await settle();
    assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,page);
    rowNamed(d,title).click();await settle();
    assert.equal(p.calls.findLast(m=>m.type===type).value,value);
    assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Subtitles/CC',`${page}: back`);
  }
  p.dom.window.close();
  // A host without them (an older player): no rows, no slider
  const {sub_second:_s,sub_text:_t,sub_mode:_m,...older}=MODEL;
  const o=modelPage(older);await settle();o.el('connect').click();await settle();
  o.w.document.querySelector('.ytp-settings-button').click();o.w.document.querySelector('[data-setting="subtitle"]').click();
  for(const title of ['Second subtitles','Text style','Subtitle mode','Brightness in HDR']) assert.equal(rowNamed(o.w.document,title),null,title);
  assert.ok(rowNamed(o.w.document,'Size and position'));
  o.dom.window.close();
  await forwardsToHost('subtitleText','yellow');
  await forwardsToHost('secondSubtitles',3);
  await forwardsToHost('subtitleMode','off');
});

test('Subtitles/CC: an open page shows the brightness the player reads back with its next status',async()=>{
  const slider=value=>({kind:'slider',title:'Brightness in HDR',value,glyph:'brightness-5',tip:'',
    steps:[{label:'Windows',title:'Windows SDR white',checked:true,enabled:true,tip:'',change:{sub_white:0}},
      {label:'203',title:'203 nits',checked:false,enabled:true,tip:'',change:{sub_white:203}}]});
  const reply=value=>({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,
    speed:1,compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0,menu:MODEL,menuRows:{sub_hdr:slider(value)},keys:{}});   // the menu's part whole, as a status has it
  const p=modelPage();p.setResponse(reply('Windows · 160 nits'));
  await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  const shown=()=>rowNamed(d,'Brightness in HDR').querySelector('.luxacris-value').textContent;
  assert.equal(shown(),'Windows · 160 nits');
  p.setResponse(reply('Windows · 240 nits'));       // the Windows SDR white changed: mpv reads back another white
  now+=2000;await p.tick();await settle();
  assert.equal(shown(),'Windows · 240 nits','the open page drawn again');
  p.dom.window.close();
});

test('Subtitles/CC: an open page checks the track the player shows, also one shown from elsewhere',async()=>{
  const reply=subtitle=>({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,
    speed:1,compare:false,picture:{},pictureSummary:'',subtitle,
    subtitleMenu:{primary:[{id:'no',name:'Off'},{id:1,name:'English'},{id:2,name:'German'}],more:[]},
    subtitleDelay:0,menu:MODEL,menuRows:{},keys:{}});
  const p=modelPage();p.setResponse(reply(1));
  await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  const checked=()=>[...d.querySelectorAll('.luxacris-menu [aria-checked="true"] .luxacris-name')].map(e=>e.textContent);
  assert.deepEqual(checked(),['English']);
  p.setResponse(reply(2));          // the player shows German now (a key, its window's menu)
  now+=2000;await p.tick();await settle();
  assert.deepEqual(checked(),['German'],'the open page drawn again');
  p.dom.window.close();
});

test('CC and c send the player its own captions toggle where it has the Subtitle mode row',async()=>{
  const p=modelPage();
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',
    subtitleMenu:{primary:[{id:'no',name:'Off'},{id:2,name:'English'}],more:[{id:4,name:'French',lang:'fr'}]},
    subtitleDelay:0,menu:MODEL,menuRows:{sub_mode:{title:'Subtitle mode',value:'Auto · English'}},
    keys:{c:'captions'}});
  const cc=p.w.document.createElement('button');cc.className='ytp-subtitles-button';
  p.w.document.querySelector('#movie_player').appendChild(cc);
  await settle();p.el('connect').click();await settle();
  cc.click();await settle();
  p.w.document.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'c',bubbles:true,cancelable:true}));await settle();
  assert.deepEqual(p.calls.filter(m=>['key','subtitle'].includes(m.type)).map(m=>[m.type,m.value]),
    [['key','captions'],['key','captions']]);
  p.dom.window.close();
});

test('Size and position: quick picks before the player answers each send their step, so they add up',async()=>{
  const p=modelPage();
  p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0,menu:MODEL});
  await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  rowNamed(d,'Size and position').click();await settle();
  const replies=[];       // the player's replies held back until both picks are sent
  p.setHook(msg=>msg.type==='subtitleStyle' ? new Promise(resolve=>replies.push(()=>resolve({ok:true,loaded:true,
    video:'aqz-KE-bpKQ',compare:false,picture:{},menu:MODEL}))) : null);
  try {
    rowNamed(d,'Larger').click();rowNamed(d,'Larger').click();
    rowNamed(d,'Lower').click();rowNamed(d,'Lower').click();
    await settle();
    assert.deepEqual(p.calls.filter(m=>m.type==='subtitleStyle').map(m=>m.value),['larger','larger','lower','lower']);
    replies.forEach(resolve=>resolve());await settle();
  } finally {p.dom.window.close();}
});

// The worker passes an owner tab's action on to the native host with its video and value.
async function forwardsToHost(type,value) {
  const b=background();await b.send({type:'connect',url:URL_A});
  const before=b.messages.length;
  assert.equal((await b.send({type,video:'aqz-KE-bpKQ',value})).ok,true);
  const sent=b.messages.slice(before);
  assert.equal(sent.length,1,`one host message for ${type}`);
  assert.deepEqual([sent[0].action,sent[0].video,sent[0].value],[type,'aqz-KE-bpKQ',value]);
}

// Playback info: the player's I overlay from YouTube's control bar.
function infoPage(response) {
  const p=page();
  p.setResponse(response);
  const cc=p.w.document.createElement('button');cc.className='ytp-subtitles-button';
  p.w.document.querySelector('.ytp-right-controls').appendChild(cc);
  return {p,cc};
}
test('Playback info: a button left of captions turns the player overlay on and shows its state',async()=>{
  const status={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},info:false};
  const {p,cc}=infoPage(status);
  await settle();
  const d=p.w.document,button=d.querySelector('.luxacris-info-button');
  assert.ok(button.hidden,'hidden until the player plays this video');
  p.el('connect').click();await settle();
  assert.equal(button.hidden,false);
  assert.equal(button.nextElementSibling,cc,'left of the captions button, as in the player');
  assert.equal(button.getAttribute('aria-pressed'),'false');
  assert.equal(button.getAttribute('aria-label'),'Playback info');
  p.setHook(msg=>msg.type==='info' ? {...status,info:msg.value} : null);
  button.click();await settle();
  assert.equal(p.calls.findLast(m=>m.type==='info').value,true);
  assert.equal(button.getAttribute('aria-pressed'),'true');
  p.setHook(null);
  p.setResponse({...status,info:false});      // turned off in the player (I there)
  await p.tick();await settle();
  assert.equal(button.getAttribute('aria-pressed'),'false');
  await forwardsToHost('info',true);
  p.dom.window.close();
});

test('Playback info: an older host gets no button',async()=>{
  const {p}=infoPage({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,
    speed:1,compare:false,picture:{}});
  await settle();p.el('connect').click();await settle();
  assert.ok(p.w.document.querySelector('.luxacris-info-button').hidden);
  p.dom.window.close();
});

const pressOn=p=>(k,options={})=>{const e=new p.w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...options});p.w.document.body.dispatchEvent(e);return e;};

test('an older host: the page keeps the menu and keys it holds and sends their revisions; a key reply merges what a key changes',async()=>{
  const keys={PageDown:'next_chapter',ArrowRight:'forward_5',m:'mute'};
  const p=page(URL_A,{older:true});await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const full={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:100,duration:600,paused:true,muted:false,
    speed:1,compare:false,info:false,picture:{},metaRevision:3,menu:{...MODEL},keys,menuRevision:7};
  p.setResponse(full);
  p.el('connect').click();await settle();
  // Nothing changed in the player: its status leaves out the menu and keys (menuRevision as held).
  const {menu:_menu,keys:_keys,...light}=full;
  p.setResponse(light);
  await p.tick();await settle();
  const status=p.calls.findLast(m=>m.type==='status');
  assert.deepEqual([status.metaRevision,status.menuRevision],[3,7]);
  const press=pressOn(p);
  try {
    assert.equal(press('PageDown').defaultPrevented,true,'the held keys still apply');await settle();
    const forwarded=p.calls.findLast(m=>m.type==='key');
    assert.deepEqual([forwarded.value,forwarded.metaRevision,forwarded.menuRevision],['next_chapter',3,7],
      'a control carries the revisions too, so its reply is light');
    const d=p.w.document;
    await openDisplay(d);
    assert.ok(rowNamed(d,'Tone curve'),'the held pages still render');
    d.body.click();
    // A key reply: what a key changes is merged (the menu and keys with their revision), not the
    // position or the pause state, which the next status brings.
    p.setHook(msg=>msg.type==='key' ? {...light,position:500,paused:false,muted:true,compare:true,subtitleDelay:0.2,
      menu:{...MODEL},keys:{...keys,n:'next_chapter'},menuRevision:8} : {...light});
    press('PageDown');await settle();await settle();
    assert.deepEqual(p.calls.findLast(m=>m.type==='key').value,'next_chapter');
    press('ArrowRight');await settle();
    assert.equal(p.calls.findLast(m=>m.type==='seek').value,105,'the position stays the status one');
    assert.equal(press('n').defaultPrevented,true,'the new keys apply');await settle();
    const after=p.calls.findLast(m=>m.type==='key');
    assert.deepEqual([after.value,after.menuRevision],['next_chapter',8]);
    now+=2000;await p.tick();await settle();
    assert.equal(p.calls.findLast(m=>m.type==='status').menuRevision,8);
  } finally {p.dom.window.close();}
});

test('a key reply brings the rows a key changes: Subtitle delay on Subtitles/CC',async()=>{
  const p=modelPage();
  const status={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{},pictureSummary:'',subtitle:'no',subtitleMenu:{primary:[{id:'no',name:'Off'}],more:[]},
    subtitleDelay:0.2,keys:{x:'subtitles_later','=':'subtitles_larger'},menu:MODEL};
  p.setResponse(status);
  await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="subtitle"]').click();
  rowNamed(d,'Subtitle delay').click();await settle();       // the page, held from here on
  d.querySelector('.luxacris-menu .luxacris-row').click();
  const later={...MODEL,sub_delay:{...MODEL.sub_delay,value:'+300 ms',rows:[{kind:'section',text:'Now +300 ms'}]}};
  p.setHook(msg=>msg.type==='key' ? {...status,subtitleDelay:0.3,menu:later} : null);
  try {
    pressOn(p)('x');await settle();
    assert.equal(p.calls.findLast(m=>m.type==='key').value,'subtitles_later');
    assert.equal(rowNamed(d,'Subtitle delay').querySelector('.luxacris-value').textContent,'+300 ms');
    // The key's reply says the page changed too: the copy held is not drawn.
    rowNamed(d,'Subtitle delay').click();
    assert.deepEqual([...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent),['Subtitle delay','…']);
    // Size and position's row on Subtitles/CC follows a key the same way.
    d.querySelector('.luxacris-menu .luxacris-row').click();
    const larger={...later,sub_style:{...MODEL.sub_style,value:'110 %'}};
    p.setHook(msg=>msg.type==='key' ? {...status,subtitleDelay:0.3,menu:larger} : null);
    pressOn(p)('=');await settle();
    assert.equal(p.calls.findLast(m=>m.type==='key').value,'subtitles_larger');
    assert.equal(rowNamed(d,'Size and position').querySelector('.luxacris-value').textContent,'110 %');
  } finally {p.dom.window.close();}
});

test('a status that leaves the menu\'s part out (for room) keeps the rows and keys, and counts no copy held as current',async()=>{
  const p=page(URL_A,{older:true});      // replies as written here
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{}};
  const part={menuRows:{display:{title:'HDR output',value:'HDR10 · 1000 nits'},sub_delay:{title:'Subtitle delay',value:'0 ms'}},
    keys:{x:'subtitles_later'},pageRevisions:{post:1}};
  let full=true;
  p.setHook(msg=>!full ? {...base} : {...base,...part,...(msg.page==='post' && msg.pageRevision!==1 ? {pages:{post:{...MODEL.post,revision:1}}} : {})});
  await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  await openPost(d);
  assert.deepEqual(shown(d),MODEL.post.rows.map(modelRow));
  d.querySelector('.ytp-settings-button').click();
  full=false;now+=2000;await p.tick();await settle();
  d.querySelector('.ytp-settings-button').click();
  assert.equal(d.querySelector('[data-setting="display"] .luxacris-value').textContent,'HDR10 · 1000 nits');
  d.querySelector('[data-setting="post"]').click();
  assert.deepEqual([...d.querySelectorAll('.luxacris-menu .luxacris-name')].map(e=>e.textContent),['Post-processing','…']);
  d.querySelector('.ytp-settings-button').click();
  pressOn(p)('x');await settle();
  assert.equal(p.calls.findLast(m=>m.type==='key')?.value,'subtitles_later','the keys kept');
  p.dom.window.close();
});

test('an open reply in the older form (a player that starts slowly answers with its own status) gives way to the next status',async()=>{
  // The host's own status names no page, so it carries 'menu'; the extension's next status names the page.
  const p=page(URL_A,{older:true});
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
    compare:false,picture:{}};
  const rows={display:{title:MODEL.display.title,value:MODEL.display.value},sub_delay:{title:MODEL.sub_delay.title,value:MODEL.sub_delay.value}};
  const later={...MODEL.post,rows:MODEL.post.rows.map(r=>r.title==='Motion' ? {...r,value:'set in the window'} : r),revision:2};
  p.setHook(msg=>msg.type==='connect' ? {...base,menu:{...MODEL},keys:{},menuRevision:5} :
    {...base,menuRows:rows,keys:{},pageRevisions:{post:2},...(msg.page==='post' && msg.pageRevision!==2 ? {pages:{post:later}} : {})});
  await settle();p.el('connect').click();await settle();
  let now=Date.now();p.w.Date.now=()=>now;
  const d=p.w.document;
  d.querySelector('.ytp-settings-button').click();d.querySelector('[data-setting="post"]').click();await settle();
  now+=2000;await p.tick();await settle();
  assert.equal(rowNamed(d,'Motion').querySelector('.luxacris-value').textContent,'set in the window');
  p.dom.window.close();
});

test('a held forwarded key runs one request at a time and stops with the key; separate presses all run',async()=>{
  const p=page();await settle();
  const base={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:100,duration:600,paused:true,muted:false,
    speed:1,compare:false,info:false,keys:{'.':'next_frame'}};
  p.setResponse(base);
  p.el('connect').click();await settle();
  const replies=[];
  p.setHook(msg=>msg.type==='key' ? new Promise(resolve=>replies.push(()=>resolve({...base}))) : {...base});
  const press=pressOn(p);
  const sent=()=>p.calls.filter(m=>m.type==='key').length;
  const reply=async()=>{replies.shift()();for(let n=0;n<4;n++) await settle();};
  try {
    press('.');await settle();
    assert.equal(sent(),1);
    for(let n=0;n<8;n++) press('.',{repeat:true});
    await settle();
    assert.equal(sent(),1,'repeats wait while a step runs');
    await reply();
    assert.equal(sent(),2,'the waiting repeats run as one step');
    await reply();
    assert.equal(sent(),2,'nothing runs after the key is let go');
    press('.');await settle();press('.');press('.');await settle();
    assert.equal(sent(),3);
    await reply();assert.equal(sent(),4);
    await reply();assert.equal(sent(),5,'each separate press runs');
    await reply();assert.equal(sent(),5);
  } finally {p.dom.window.close();}
});

// ---- Picture processing on other sites (edge-extension/processing/) ----

function processingLogic() {
  const context = vm.createContext({URL, TextDecoder});
  vm.runInContext(read('processing/logic.js'), context);
  return context.LuxAcrisLogic;
}
const flush = async (n = 30) => { for (let i = 0; i < n; i++) await settle(); };

test('processing settings are validated per site and stages come in chain order', () => {
  const L = processingLogic();
  const o = 'https://video.example';
  assert.deepEqual({...L.settings(null, o)}, {...L.DEFAULTS});
  const s = L.settings({[o]: {on: true, deband: 'quality', restore: 'bogus', double: 'on', brightness: 99,
    contrast: 40, saturation: 120.4, expand: 'yes'}}, o);
  assert.equal(s.on, true);
  assert.equal(s.restore, 'off');
  assert.equal(s.brightness, 20);
  assert.equal(s.contrast, 50);
  assert.equal(s.saturation, 120);
  assert.equal(s.expand, false);
  assert.deepEqual([...L.wanted(s)], ['deband', 'double', 'upscale', 'downscale', 'levels']);
  assert.deepEqual([...L.wanted({...L.DEFAULTS, restore: 'detail', deband: 'compressed'})], ['restore', 'deband']);
  assert.equal(L.settings({'https://other.example': {on: true}}, o).on, false);
  const sites = vm.createContext({chrome: {}, URL});
  vm.runInContext(read('shared.js'), sites);
  vm.runInContext(read('processing/sites.js'), sites);
  assert.equal(sites.LuxAcris.excluded('https://www.youtube.com/watch?v=x'), 'youtube');
  assert.equal(sites.LuxAcris.excluded('https://m.youtube.com/'), 'youtube');
  assert.equal(sites.LuxAcris.excluded('chrome://extensions'), 'page');
  assert.equal(sites.LuxAcris.excluded('https://notyoutube.com/'), null);
  assert.equal(sites.LuxAcrisSites.pattern('https://a.example:8080/x?y'), 'https://a.example/*');
  assert.equal(sites.LuxAcrisSites.pattern('http://a.example/'), 'http://a.example/*');   // the scheme is kept
  for (const label of Object.values(L.OFF)) assert.ok(!label.includes('Lux Acris'), label);
  assert.deepEqual({...L.CHOICES.double}, {on: 'On', off: 'Off'});
  assert.equal(L.settings({[o]: {double: 'rescale'}}, o).double, 'on');
  assert.equal(L.CHOICES.deband.quality, 'Deband · detail-preserving');
});

test('a stage runs at the site\'s choice, or at Auto\'s answer for the video\'s size', () => {
  const L = processingLogic(), site = 'https://video.example';
  const at = (saved, w, h) => {
    const [restore, deband, sharpen] = saved;
    const s = L.settings({[site]: {on: true, restore, deband, sharpen}}, site);
    return ['restore', 'deband', 'sharpen'].map(stage => L.preset(s, stage, w, h));
  };
  // Restore's Auto runs on a video that does not hold a 2560x1440 frame (long side, short side): sizes between
  // the usual ones count as the usual stream below them. It is off on one that holds it, either way round.
  for (const [w, h] of [[640, 360], [1920, 1080], [1080, 1920], [1920, 1088], [1920, 1200], [2048, 858],
    [1998, 1080], [2048, 1080], [2048, 1152], [2560, 1080], [3840, 1080], [2559, 1440], [2560, 1439], [1439, 2560]])
    assert.deepEqual(at(['auto', 'auto', 'auto'], w, h), ['detail', 'compressed', 'medium'], `${w}x${h}`);
  for (const [w, h] of [[2560, 1440], [1440, 2560], [3440, 1440], [3840, 1600], [3840, 2160]])
    assert.deepEqual(at(['auto', 'auto', 'auto'], w, h), [null, 'compressed', 'medium'], `${w}x${h}`);
  for (const [w, h] of [[1920, 1080], [3840, 2160]]) {
    assert.deepEqual(at(['compressed', 'quality', 'high'], w, h), ['compressed', 'quality', 'high']);
    assert.deepEqual(at(['off', 'off', 'off'], w, h), ['off', 'off', 'off']);
  }
});

test('Sharpen is chosen per site, off in older sites with no choice, and runs last, on the picture as shown', () => {
  const L = processingLogic();
  const o = 'https://video.example';
  assert.equal(L.DEFAULTS.sharpen, 'off');
  assert.equal(L.settings({[o]: {on: true, sharpen: 'max'}}, o).sharpen, 'off');
  assert.equal(L.settings({[o]: {on: true, sharpen: 'high'}}, o).sharpen, 'high');
  assert.deepEqual([...L.OUTPUT], ['sharpen']);
  assert.deepEqual([...L.wanted({...L.DEFAULTS, sharpen: 'medium', deband: 'quality', double: 'on', contrast: 110})],
    ['deband', 'double', 'upscale', 'downscale', 'levels', 'sharpen']);
  assert.deepEqual([...L.wanted({...L.DEFAULTS, sharpen: 'low'})], ['sharpen']);
  assert.deepEqual(Object.keys(L.CHOICES.sharpen), ['auto', 'off', 'low', 'medium', 'high']);
  // The strengths offered are the ones sharpen.js has a pass for (the player's).
  const page = vm.createContext({});
  vm.runInContext(read('processing/sharpen.js'), page);
  assert.equal(page.LuxAcrisSharpen.available(), null);
  assert.deepEqual([...page.LuxAcrisSharpen.strengths], ['low', 'medium', 'high']);
});

test('Denoise is chosen per site, off unless chosen, first of the plane stages, with the levels its script runs', () => {
  const L = processingLogic();
  const o = 'https://video.example';
  assert.equal(L.DEFAULTS.denoise, 'off');
  assert.equal(L.settings({[o]: {on: true}}, o).denoise, 'off');
  assert.equal(L.settings({[o]: {on: true, denoise: 'medium-temporal'}}, o).denoise, 'off');
  assert.equal(L.settings({[o]: {on: true, denoise: 'strong'}}, o).denoise, 'strong');
  assert.deepEqual([...L.wanted({...L.DEFAULTS, deband: 'quality', restore: 'detail', denoise: 'medium'})],
    ['denoise', 'restore', 'deband']);
  assert.deepEqual({...L.CHOICES.denoise}, {off: 'Off', medium: 'Denoise · keeps grain', strong: 'Denoise · removes grain'});
  const page = vm.createContext({});
  vm.runInContext(read('processing/denoise.js'), page);
  assert.deepEqual([...page.LuxAcrisDenoise.presets], ['medium', 'strong']);
  assert.equal(page.LuxAcrisDenoise.available(null, {width: 16, height: 16}), null);
  assert.equal(page.LuxAcrisDenoise.available(null, {width: 15, height: 360}), 'too-small');
  assert.equal(page.LuxAcrisDenoise.available(null, {width: 640, height: 15}), 'too-small');
  assert.equal(L.verdictText({state: 'off', reason: 'too-small'}), 'Off · picture too small');
});

test('Denoise runs each plane on the grid and scales the player uses for its size and bit depth, in the layout the device holds', async () => {
  const page = vm.createContext({GPUShaderStage: {COMPUTE: 4}, GPUBufferUsage: {STORAGE: 128, UNIFORM: 64, COPY_DST: 8}});
  vm.runInContext(read('processing/denoise.js'), page);
  let log = [];
  const destroyed = [];
  const device = {
    limits: {maxComputeWorkgroupStorageSize: 32768, maxComputeInvocationsPerWorkgroup: 1024},
    createBindGroupLayout: d => d, createPipelineLayout: d => d, createShaderModule: d => d,
    createComputePipelineAsync: async d => ({code: d.compute.module.code}),
    createBuffer: d => ({...d, destroy() { destroyed.push(d.size); }}),
    createBindGroup: d => d,
    queue: {writeBuffer: (b, o, data) => log.push(['uniform', [...new Int32Array(data, 0, 3)],
      [...new Float32Array(data, 12, 4)]])},
  };
  const planes = (w, h) => [{index: 0, width: w, height: h, components: 1},
    {index: 1, width: Math.ceil(w / 2), height: Math.ceil(h / 2), components: 2}];
  async function run(w, h, preset, bits) {
    log = [];
    const stage = await page.LuxAcrisDenoise.create(device, planes(w, h), preset, bits);
    let pipe = null;
    stage.encode({setBindGroup() {}, setPipeline: p => { pipe = p; },
      dispatchWorkgroups: (...a) => log.push(['dispatch', a, /const T = (\d+);/.exec(pipe.code)?.[1] ?? '',
        pipe.code.includes('W5'), /@workgroup_size\(([^)]*)\)/.exec(pipe.code)[1]])},
    [{label: 'y0'}, {label: 'c0'}], [{label: 'y1'}, {label: 'c1'}]);
    stage.destroy();
    return log;
  }
  // The grids and values the player's generator gives these planes (luxacris/denoise.py, generate: its luma and
  // chroma passes at this size and depth, in its layout for a large workgroup): 2560x1440 at 10 bits, and 641x361 at
  // 8 bits, which no grid divides.
  assert.deepEqual(await run(2560, 1440, 'strong', 10), [
    ['uniform', [2560, 1440, 16], [1024, Math.fround(1.00520833), 255.75, 4]],
    ['uniform', [1280, 720, 8], [1024, Math.fround(1.00520833), 255.75, 4]],
    ['dispatch', [1, 1], '', false, '256'], ['dispatch', [160, 90], '', false, '8, 8'],
    ['dispatch', [160, 90], '', false, '8, 8'], ['dispatch', [63, 36], '41', true, '16, 32'],
    ['dispatch', [1, 1], '', false, '256'], ['dispatch', [160, 90], '', false, '8, 8'],
    ['dispatch', [160, 90], '', false, '8, 8'], ['dispatch', [52, 29], '25', true, '16, 32']]);
  assert.equal(destroyed.length, 8);
  assert.deepEqual(await run(641, 361, 'medium', 8), [
    ['uniform', [641, 361, 8], [4096, Math.fround(1.08333333), 255, 1]],
    ['uniform', [321, 181, 8], [4096, Math.fround(1.08333333), 255, 1]],
    ['dispatch', [1, 1], '', false, '256'], ['dispatch', [80, 45], '', false, '8, 8'],
    ['dispatch', [80, 45], '', false, '8, 8'], ['dispatch', [16, 9], '41', false, '16, 32'],
    ['dispatch', [1, 1], '', false, '256'], ['dispatch', [40, 22], '', false, '8, 8'],
    ['dispatch', [40, 22], '', false, '8, 8'], ['dispatch', [13, 8], '25', false, '16, 32']]);
  // With 256 threads a workgroup, the player's default layout; with WebGPU's default limits, its layout for a small
  // workgroup; below that in memory or in threads, none: the GPU cannot run it.
  const fourth = async () => (await run(641, 361, 'medium', 8)).filter(e => e[0] === 'dispatch' && e[2]);
  device.limits = {maxComputeWorkgroupStorageSize: 32768, maxComputeInvocationsPerWorkgroup: 256};
  assert.deepEqual(await fourth(), [['dispatch', [16, 9], '41', false, '16, 16'], ['dispatch', [13, 8], '25', false, '16, 16']]);
  device.limits = {maxComputeWorkgroupStorageSize: 16384, maxComputeInvocationsPerWorkgroup: 256};
  assert.deepEqual(await fourth(), [['dispatch', [26, 15], '25', false, '16, 16'], ['dispatch', [22, 13], '15', false, '16, 16']]);
  // Each layout runs on a device that holds just what it needs.
  for (const [need, threads, sizes] of JSON.parse(/const G = (\[.*\]);/.exec(read('processing/denoise.js'))[1])) {
    device.limits = {maxComputeWorkgroupStorageSize: need, maxComputeInvocationsPerWorkgroup: threads};
    assert.deepEqual((await fourth()).map(e => [e[2], e[4]]),
      [[String(sizes.Y[1]), `16, ${threads / 16}`], [String(sizes.C[1]), `16, ${threads / 16}`]]);
  }
  for (const [storage, threads] of [[16351, 1024], [32768, 255]]) {
    device.limits = {maxComputeWorkgroupStorageSize: storage, maxComputeInvocationsPerWorkgroup: threads};
    await assert.rejects(page.LuxAcrisDenoise.create(device, planes(641, 361), 'medium', 8), {reason: 'gpu-error'});
  }
  await assert.rejects(page.LuxAcrisDenoise.create(device, planes(640, 360), 'medium-temporal', 8), {reason: 'unsupported'});
});

test('processing follows object-fit and object-position, letterboxing included', () => {
  const L = processingLogic();
  const box = {x: 10, y: 20, width: 640, height: 480};
  const contain = L.fit(box, 1920, 1080, 'contain', '50% 50%');
  assert.deepEqual({...contain.dest}, {x: 10, y: 80, width: 640, height: 360});
  assert.deepEqual({...contain.uv}, {x: 0, y: 0, width: 1, height: 1});
  const cover = L.fit(box, 1920, 1080, 'cover', '50% 50%');
  assert.equal(cover.dest.height, 480);
  assert.ok(Math.abs(cover.uv.width - 0.75) < 1e-9);
  assert.ok(Math.abs(cover.uv.x - 0.125) < 1e-9);
  assert.deepEqual({...cover.visible}, {...box});
  const left = L.fit(box, 1920, 1080, 'cover', 'left top');
  assert.equal(left.uv.x, 0);
  const fill = L.fit(box, 1920, 1080, 'fill');
  assert.deepEqual({...fill.dest}, {...box});
  const none = L.fit(box, 320, 180, 'none', 'right bottom');
  assert.deepEqual({...none.dest}, {x: 330, y: 320, width: 320, height: 180});
  assert.equal(L.fit(box, 0, 0), null);
  const cb = L.contentBox({left: 0, top: 0, width: 100, height: 50},
    {borderLeftWidth: '2px', paddingLeft: '3px', borderTopWidth: '1px', paddingTop: '0px', borderRightWidth: '2px',
      paddingRight: '3px', borderBottomWidth: '1px', paddingBottom: '0px'});
  assert.deepEqual({...cb}, {x: 5, y: 1, width: 90, height: 48});
});

test('processing colours, depth and the guard reasons', () => {
  const L = processingLogic();
  const c8 = L.colours({matrix: 'bt709', fullRange: false}, 8);
  assert.equal(c8.kr, 0.2126);
  assert.equal(c8.yoff, 16);
  assert.equal(c8.yscale, 219);
  assert.equal(c8.cscale, 224);
  const c10 = L.colours({matrix: 'smpte170m', fullRange: false}, 10);
  assert.equal(c10.kr, 0.299);
  assert.equal(c10.yoff, 64);
  assert.equal(c10.yscale, 876);
  assert.equal(L.colours({matrix: 'bt709', fullRange: true}, 8).yscale, 255);
  assert.equal(L.bits('NV12'), 8);
  assert.equal(L.bits('I420P10'), 10);
  assert.equal(L.precheck({mediaKeys: {}}), 'protected');
  assert.equal(L.precheck({mediaKeys: null}), null);
  assert.equal(L.readFailure({name: 'SecurityError'}, {}), 'cross-origin');
  assert.equal(L.readFailure({name: 'InvalidStateError'}, {}), 'protected');
  assert.equal(L.readFailure({name: 'SecurityError'}, {mediaKeys: {}}), 'protected');
  assert.equal(L.hdr({transfer: 'pq'}), true);
  assert.equal(L.hdr({transfer: 'hlg'}), true);
  assert.equal(L.hdr({transfer: 'bt709'}), false);
  // Firefox reports no colour space; Chromium a null transfer for an SDR one it does not name (bt470bg).
  assert.equal(L.coloursUnknown({primaries: null, transfer: null, matrix: null, fullRange: null}), true);
  assert.equal(L.coloursUnknown(undefined), true);
  assert.equal(L.coloursUnknown({primaries: 'bt709', transfer: null, matrix: 'bt470bg', fullRange: false}), false);
  assert.equal(L.coloursUnknown({primaries: null, transfer: null, matrix: null, fullRange: false}), false);
});

test('the per-machine gate runs the whole chain where it fits the frame interval, else steps Restore down first', () => {
  const L = processingLogic();
  const step = 1 / 30;
  assert.equal(L.interval([0, step, 2 * step]), null);
  assert.ok(Math.abs(L.interval([0, step, 2 * step, 3 * step, 4 * step]) - 1000 / 30) < 1e-6);
  assert.ok(Math.abs(L.interval([0, step, 2 * step, 3 * step], 2) - 1000 / 60) < 1e-6);
  // A seek (a long jump) does not count as a frame interval.
  assert.ok(Math.abs(L.interval([0, step, 2 * step, 30, 30 + step, 30 + 2 * step]) - 1000 / 30) < 1e-6);
  const times = {'restore+deband+levels': 21, 'restore-luma+deband+levels': 15, 'deband+levels': 12, levels: 1,
    'restore-luma+levels': 6, 'restore+levels': 10};
  const timed = [];
  const timing = list => { timed.push(list.join('+')); return times[list.join('+')]; };
  const wanted = ['restore', 'deband', 'levels'];
  // At 24 fps the whole chain fits: it alone is timed.
  let g = L.gate(wanted, timing, 1000 / 24);
  assert.deepEqual([...g.running], ['restore', 'deband', 'levels']);
  assert.deepEqual(timed, ['restore+deband+levels']);
  assert.equal(L.verdictText(g.verdicts.restore), 'On');
  // At 60 fps it does not: Restore runs its luma net alone, and Deband and the levels keep running.
  g = L.gate(wanted, timing, 1000 / 60);
  assert.deepEqual([...g.running], ['restore-luma', 'deband', 'levels']);
  assert.equal(L.verdictText(g.verdicts.restore), 'On · luma only for this GPU');
  assert.equal(L.verdictText(g.verdicts.restore, true), 'Held while Compare original is on');
  assert.equal(L.verdictText(g.verdicts.deband), 'On');
  // At 100 fps Deband does not fit even with Restore off: it is off with its chain's time, and Restore runs whole.
  g = L.gate(wanted, timing, 10);
  assert.deepEqual([...g.running], ['restore', 'levels']);
  assert.deepEqual({...g.verdicts.deband}, {state: 'off', reason: 'slow', ms: 12});
  assert.equal(L.verdictText(g.verdicts.deband), 'Off · too slow on this GPU (12 ms per frame)');
  // Paused before playback: the interval is unknown and nothing is too slow yet.
  assert.deepEqual([...L.gate(wanted, timing, null).running], ['restore', 'deband', 'levels']);
  // A chain not timed yet is the one to time; meanwhile every stage is being timed.
  const measuring = L.gate(['restore', 'deband'], () => undefined, 1000 / 60);
  assert.deepEqual([...measuring.pending], ['restore', 'deband']);
  assert.deepEqual(Object.values(measuring.verdicts).map(v => v.state), ['measuring', 'measuring']);
  // The whole chain timed and too slow: the players' first combination, Restore luma only, is timed next.
  const next = L.gate(['restore', 'deband'], list => list.join('+') === 'restore+deband' ? 99 : undefined, 33);
  assert.deepEqual([...next.pending], ['restore-luma', 'deband']);
  assert.equal(L.gate(['double'], () => undefined, null).verdicts.double.state, 'measuring');
  assert.equal(L.verdictText(L.gate(['double'], () => ({reason: 'not-loaded', stage: 'double'}), null).verdicts.double),
    'Off · could not be loaded; reload the page to try again');
  assert.equal(L.slowText(4.25), 'Off · too slow on this GPU (4.3 ms per frame)');
  assert.notEqual(L.gateKey({vendor: 'amd'}, 'Chrome 154', '1.1.0', 1920, 1080, ['deband:quality']),
    L.gateKey({vendor: 'amd'}, 'Chrome 155', '1.1.0', 1920, 1080, ['deband:quality']));
  assert.notEqual(L.gateKey({vendor: 'amd'}, 'Chrome 154', '1.1.0', 1920, 1080, ['deband:quality']),
    L.gateKey({vendor: 'nvidia'}, 'Chrome 154', '1.1.0', 1920, 1080, ['deband:quality']));
  assert.notEqual(L.gateKey({vendor: 'amd'}, 'Chrome 154', '1.1.0', 1920, 1080, ['deband:quality']),
    L.gateKey({vendor: 'amd'}, 'Chrome 154', '1.1.1', 1920, 1080, ['deband:quality']));
});

test("the gate gives stages up in the order of the players' Fit to this GPU, Noise reduction last", () => {
  const L = processingLogic();
  const cost = {denoise: 10, restore: 6, 'restore-luma': 4, deband: 3, double: 9, upscale: 1, downscale: 5, levels: 0.5,
    sharpen: 2};
  const timed = [];
  const timing = list => { timed.push(list.join('+')); return list.reduce((t, n) => t + cost[n], 0); };
  const wanted = ['denoise', 'restore', 'deband', 'double', 'upscale', 'downscale', 'levels', 'sharpen'];
  const enlarged = [['double', 'upscale'], ['upscale']];
  for (const [ms, running] of [
    [31.5, ['denoise', 'restore', 'deband', 'double', 'upscale', 'levels', 'sharpen']],
    // Restore luma only first.
    [30, ['denoise', 'restore-luma', 'deband', 'double', 'upscale', 'levels', 'sharpen']],
    // Upscale in place of Double next, where it is enough: Restore runs whole again beside it.
    [25, ['denoise', 'restore', 'deband', 'upscale', 'levels', 'sharpen']],
    // Restore off with it.
    [20, ['denoise', 'deband', 'upscale', 'levels', 'sharpen']],
    // Sharpen off, then Deband off.
    [15, ['denoise', 'deband', 'upscale', 'levels']],
    [12, ['denoise', 'upscale', 'levels']],
    // What the players never give up goes last: the levels, then Upscale, then Noise reduction.
    [11, ['denoise', 'upscale']],
    [10.2, ['denoise']],
    // Noise reduction alone does not fit: off, and the others run as they fit without it.
    [9, ['deband', 'upscale', 'levels', 'sharpen']],
  ]) assert.deepEqual([...L.gate(wanted, timing, ms, enlarged).running], running, String(ms));
  // A small shortfall: the whole chain, then the players' first combination, which fits.
  timed.length = 0;
  let g = L.gate(wanted, timing, 30, enlarged);
  assert.deepEqual(timed, ['denoise+restore+deband+double+upscale+levels+sharpen',
    'denoise+restore-luma+deband+double+upscale+levels+sharpen']);
  assert.equal(g.steps, 1);
  // A larger one: the ladder's steps added one by one until the chain fits (Upscale in place of Double), then each
  // step before it left out again, from the last back, where the chain still fits (Restore whole again); a step
  // that changes nothing here (Downscale's, with Upscale from the source) is passed over.
  timed.length = 0;
  g = L.gate(wanted, timing, 25, enlarged);
  assert.deepEqual(timed, ['denoise+restore+deband+double+upscale+levels+sharpen',
    'denoise+restore-luma+deband+double+upscale+levels+sharpen', 'denoise+deband+double+upscale+levels+sharpen',
    'denoise+deband+upscale+levels+sharpen', 'denoise+restore-luma+deband+upscale+levels+sharpen',
    'denoise+restore+deband+upscale+levels+sharpen']);
  assert.equal(g.steps, 1);
  // Where a lighter chain reads slower than a heavier one (timings held), the players' first combination that
  // fits is taken: Restore luma only, not Sharpen off.
  const held = {'restore+deband+sharpen': 19, 'deband+sharpen': 18, 'restore-luma+deband+sharpen': 16};
  assert.deepEqual([...L.gate(['restore', 'deband', 'sharpen'], list => held[list.join('+')], 1000 / 60).running],
    ['restore-luma', 'deband', 'sharpen']);
  assert.deepEqual({...g.verdicts.double}, {state: 'off', reason: 'slow', ms: 25.5});
  assert.deepEqual({...g.verdicts.upscale}, {state: 'on'});
  assert.equal(g.verdicts.downscale, undefined);
  g = L.gate(wanted, timing, 9, enlarged);
  assert.deepEqual({...g.verdicts.denoise}, {state: 'off', reason: 'slow', ms: 10});
  assert.equal(g.steps, 3, 'Upscale in place of Double, Restore off and Noise reduction off');
  assert.equal(g.late, false);
  // Shrinking: Downscale goes (Bilinear shrinks in its place) before Sharpen and Deband.
  g = L.gate(['deband', 'double', 'upscale', 'downscale', 'sharpen'], timing, 8, [['downscale']]);
  assert.deepEqual([...g.running], ['deband', 'sharpen']);
  assert.deepEqual({...g.verdicts.downscale}, {state: 'off', reason: 'slow', ms: 10});
  // A stage that cannot run here is off with its reason, the others as they fit.
  g = L.gate(['restore', 'deband'], list => list.some(n => n.startsWith('restore'))
    ? {reason: 'too-large', stage: list.find(n => n.startsWith('restore'))} : 3, 40);
  assert.deepEqual([...g.running], ['deband']);
  assert.equal(L.verdictText(g.verdicts.restore), 'Off · this video is too large for Restore on this GPU');
  // A stage that cannot run in one chain is given up itself, never stepped around for time: Deband here, though the
  // players' order would give up Restore's chroma first; and a scaler after Double gives up Double's chain.
  timed.length = 0;
  g = L.gate(['restore', 'deband'], list => list.join('+') === 'restore+deband' ? {reason: 'gpu-memory', stage: 'deband'}
    : timing(list), 1000 / 60);
  assert.deepEqual([...g.running], ['restore']);
  assert.equal(L.verdictText(g.verdicts.deband), 'Off · not enough GPU memory');
  assert.equal(L.verdictText(g.verdicts.restore), 'On');
  assert.deepEqual([g.steps, timed], [0, ['restore']]);
  g = L.gate(['double', 'upscale', 'downscale'], list => list.includes('double') ? {reason: 'gpu-memory', stage: 'upscale'}
    : timing(list), 1000 / 60, enlarged);
  assert.deepEqual([...g.running], ['upscale']);
  assert.equal(L.verdictText(g.verdicts.double), 'Off · not enough GPU memory');
  // Found while stepping down: the stage is given up and the gate decides again from the whole chain without it.
  const readings = {'restore+deband': 20, restore: 6, 'restore-luma': 4, deband: 3};
  g = L.gate(['restore', 'deband'], list => list.join('+') === 'restore-luma+deband'
    ? {reason: 'gpu-memory', stage: 'deband'} : readings[list.join('+')], 1000 / 60);
  assert.deepEqual([[...g.running], g.steps], [['restore'], 0]);
  assert.equal(L.verdictText(g.verdicts.deband), 'Off · not enough GPU memory');
  // Found while taking steps back: the same.
  const back = {'restore+deband+sharpen': 20, 'restore-luma+deband+sharpen': 19, 'deband+sharpen': 18, deband: 10,
    'restore+sharpen': 9};
  g = L.gate(['restore', 'deband', 'sharpen'], list => list.join('+') === 'restore-luma+deband'
    ? {reason: 'gpu-memory', stage: 'deband'} : back[list.join('+')], 1000 / 60);
  assert.deepEqual([[...g.running], g.steps], [['restore', 'sharpen'], 0]);
  assert.equal(L.verdictText(g.verdicts.deband), 'Off · not enough GPU memory');
  // A stage that cannot run stays off through the steps for time: here Restore, while Deband goes for time.
  g = L.gate(['restore', 'deband', 'sharpen'], list => list.some(n => n.startsWith('restore'))
    ? {reason: 'too-large', stage: list.find(n => n.startsWith('restore'))} : {'deband+sharpen': 20, deband: 18, sharpen: 2}[list.join('+')],
  1000 / 60);
  assert.deepEqual([[...g.running], g.steps], [['sharpen'], 1]);
  assert.equal(L.verdictText(g.verdicts.restore), 'Off · this video is too large for Restore on this GPU');
});

test("Keep my choices runs the chain as chosen and says when frames drop; a stage that cannot run is off in it too", () => {
  const L = processingLogic();
  const costs = {denoise: 24, 'denoise+restore': 30, restore: 6, 'restore-luma': 4};
  const timing = list => costs[list.join('+')];
  // Strong Noise reduction at 24 ms of a 60 fps video: Auto turns it off, Keep my choices keeps it, frames drop.
  let g = L.gate(['denoise'], timing, 1000 / 60);
  assert.deepEqual([...g.running], []);
  assert.equal(L.verdictText(g.verdicts.denoise), 'Off · too slow on this GPU (24 ms per frame)');
  g = L.gate(['denoise'], timing, 1000 / 60, undefined, true);
  assert.deepEqual([...g.running], ['denoise']);
  assert.equal(L.verdictText(g.verdicts.denoise), 'On');
  assert.deepEqual([g.steps, g.late], [0, true]);
  assert.equal(L.gate(['denoise'], timing, 1000 / 24, undefined, true).late, false);
  // Restore stays whole, never luma only; a stage that cannot be made is off with its reason, the others run.
  assert.deepEqual([...L.gate(['denoise', 'restore'], timing, 1000 / 60, undefined, true).running], ['denoise', 'restore']);
  g = L.gate(['denoise', 'restore'], list => list.includes('denoise') ? {reason: 'gpu-memory', stage: 'denoise'} : timing(list),
    1000 / 60, undefined, true);
  assert.deepEqual([...g.running], ['restore']);
  assert.equal(L.verdictText(g.verdicts.denoise), 'Off · not enough GPU memory');
  assert.equal(L.verdictText(g.verdicts.restore), 'On');
  assert.equal(g.steps, 0);
  // What runs is late where its own time is over the interval.
  g = L.gate(['denoise', 'restore'], list => list.includes('denoise') ? {reason: 'gpu-memory', stage: 'denoise'} : 30,
    1000 / 60, undefined, true);
  assert.deepEqual([[...g.running], g.late], [['restore'], true]);
  // The row, in the players' words; the setting with the site's others, Auto by default.
  assert.deepEqual([['auto', 0, false, false], ['auto', 0, false, true], ['auto', 1, false, false], ['auto', 2, false, false],
    ['keep', 0, false, true], ['keep', 0, true, false], ['keep', 0, true, false, true], ['auto', 1, false, false, true],
    ['auto', 1, false, true]].map(args => L.fitText(...args)), ['Auto', 'Auto · measuring…', 'Auto · 1 step down',
    'Auto · 2 steps down', 'Keep my choices', 'Keep my choices · frames drop',
    'Keep my choices · held while Compare original is on', 'Auto · held while Compare original is on', 'Auto · 1 step down']);
  const origin = 'https://video.example';
  assert.equal(L.settings({}, origin).gpuFit, 'auto');
  assert.equal(L.settings({[origin]: {on: true, gpuFit: 'keep'}}, origin).gpuFit, 'keep');
  assert.equal(L.settings({[origin]: {on: true, gpuFit: 'toString'}}, origin).gpuFit, 'auto');
  assert.equal(L.allowed(20, 16.7), false);
  assert.equal(L.allowed(20, 16.7, true), true);
  assert.equal(L.allowed('gpu-memory', 16.7, true), false);
});

test('stored gate timings: failures and too-slow timings are timed again after a day, all after 30 days', () => {
  const L = processingLogic();
  const day = 864e5, now = 100 * day;
  assert.equal(L.gateEntry(undefined, now, 40), undefined);
  assert.equal(L.gateEntry(12.5, now, 40), undefined, 'a bare number from an older store is timed again');
  assert.equal(L.gateEntry({ms: 12.5, at: now - 2 * day}, now, 40), 12.5);
  assert.equal(L.gateEntry({ms: 12.5, at: now - 31 * day}, now, 40), undefined);
  assert.equal(L.gateEntry({ms: 0, at: now}, now, 40), undefined, 'a 0 ms timing never passes');
  // Too slow for this interval: kept for a day, then timed again.
  assert.equal(L.gateEntry({ms: 20, at: now - day / 2}, now, 16.7), 20);
  assert.equal(L.gateEntry({ms: 20, at: now - 2 * day}, now, 16.7), undefined);
  assert.equal(L.gateEntry({ms: 20, at: now - 2 * day}, now, null), 20, 'unknown interval: nothing is too slow');
  // A failure is kept apart from the timings: an older store's failure among them is timed again.
  assert.equal(L.gateEntry({fail: 'untimed', at: now - day / 2}, now, 40), undefined);
  assert.equal(L.failure({fail: 'gpu-memory', at: now - day / 2}, now), 'gpu-memory');
  assert.equal(L.failure({fail: 'gpu-memory', at: now - 2 * day}, now), null);
  assert.equal(L.failure({ms: 3, at: now}, now), null);
  const many = {};
  for (let i = 0; i < 250; i++) many[`k${i}`] = {ms: 1, at: now - i * 1000};
  many.old = {ms: 1, at: now - 40 * day};
  const kept = L.pruneGates(many, now, 200);
  assert.equal(Object.keys(kept).length, 200);
  assert.ok('k0' in kept && !('k249' in kept) && !('old' in kept));
  assert.equal(L.gpuFailure({message: 'Out of memory'}), 'gpu-memory');
  assert.equal(L.gpuFailure({message: 'Invalid buffer'}), 'gpu-error');
  assert.equal(L.verdictText({state: 'off', reason: 'gpu-memory'}), 'Off · not enough GPU memory');
  assert.equal(L.transformReason({transform: 'none'}), null);
  assert.equal(L.transformReason({transform: 'matrix(1.5, 0, 0, 1.5, 10, 20)'}), null, 'moved and enlarged');
  assert.equal(L.transformReason({transform: 'matrix(-1, 0, 0, 1, 0, 0)'}), 'transformed', 'mirrored');
  assert.equal(L.transformReason({transform: 'matrix(0, 1, -1, 0, 0, 0)'}), 'transformed', 'turned');
  assert.equal(L.transformReason({transform: 'scaleX(-1)'}), 'transformed');
  assert.equal(L.transformReason({transform: 'none', rotate: '90deg'}), 'transformed');
  assert.equal(L.transformReason({transform: 'none', rotate: 'none', scale: '-1 1'}), 'transformed');
  assert.equal(L.transformReason({transform: 'none', rotate: '0deg', scale: '2'}), null);
});

// A cue as Chrome gives it (VTTCue's defaults), for the rules of the browser's subtitles. `gives`: the settings its VTTCue
// has (Chrome 159 and Edge 158 have neither lineAlign nor positionAlign; a later browser may).
const vttCue = (settings, gives = []) => Object.assign(Object.create({id: '', startTime: 0, endTime: 10, text: '', align: 'center',
  position: 'auto', size: 100, line: 'auto', snapToLines: true, vertical: '', region: null, getCueAsHTML() {},
  ...Object.fromEntries(gives.map(s => [s, {lineAlign: 'start', positionAlign: 'auto'}[s]]))}), settings);

test('a WebVTT file as the browser reads it: the alignments of its cues the browser gives the page no way to read, and its STYLE blocks', () => {
  const L = processingLogic();
  const read = text => { const f = L.vttFile(text); return f && {cues: Object.fromEntries([...f.cues].map(([k, v]) => [k, v && {...v}])), styles: [...f.styles]}; };
  const one = settings => Object.values(read(`WEBVTT\n\n00:00:01.000 --> 00:00:02.000 ${settings}\nx\n`).cues)[0];
  // No file without the signature (another type answered).
  for (const text of ['', 'WEBVTTX\n', '<html>WEBVTT', ' WEBVTT\n']) assert.equal(L.vttFile(text), null, JSON.stringify(text));
  // Its cues by key: times to the millisecond, identifier and text; CRLF and a BOM as the browser reads them; STYLE
  // before the first cue only; REGION and NOTE blocks left out; a timings line right after a cue's text starts a new cue.
  assert.deepEqual(read('\uFEFFWEBVTT - header\r\nKind: captions\r\n\r\nSTYLE\r\n::cue { color: lime }\r\n\r\nREGION\r\nid:r\r\n\r\n' +
    'NOTE a note\r\n\r\nfirst\r\n00:00:01.000 --> 00:00:02.500 line:70%,end position:30%,line-left\r\nhello\r\nworld\r\n\r\n' +
    '1:00:00.000 --> 1:00:01.000\r\nnext\r\n00:00:03.000 --> 00:00:04.000 position:90%,line-right\r\nthird\r\n\r\n' +
    'STYLE\r\n::cue { color: red }\r\n'), {cues: {
    '1000>2500 first\nhello\nworld': {lineAlign: 'end', positionAlign: 'line-left'},
    '3600000>3601000 \nnext': {lineAlign: 'start', positionAlign: 'auto'},
    '3000>4000 \nthird': {lineAlign: 'start', positionAlign: 'line-right'}}, styles: ['::cue { color: lime }']});
  assert.equal(L.cueKey({startTime: 1, endTime: 2.5, id: 'first', text: 'hello\nworld'}), '1000>2500 first\nhello\nworld');
  assert.equal(L.cueKey({startTime: 3600.0000001, endTime: 3601, id: '', text: 'next'}), '3600000>3601000 \nnext');
  assert.equal(L.cueKey({startTime: 1.001, endTime: 2.002, id: '', text: 'x'}), '1001>2002 \nx', 'times to the nearest millisecond');
  // A cue right after the signature's line, with no empty line between (the header ends at a line with "-->").
  assert.deepEqual(Object.keys(read('WEBVTT\n00:00:01.000 --> 00:00:02.000 line:50%,end\nx\n').cues), ['1000>2000 \nx']);
  // The line and position settings as Chrome's parser takes them: an alignment the setting gives, the whole setting
  // left out for any other suffix or value, a later setting over an earlier one, one without an alignment keeping it.
  for (const [settings, lineAlign, positionAlign] of [
    ['line:70%,end', 'end', 'auto'], ['line:-2,center', 'center', 'auto'], ['line:0.5%,start', 'start', 'auto'],
    ['line:70%,End', 'start', 'auto'], ['line:70%,end,x', 'start', 'auto'], ['line:101%,end', 'start', 'auto'],
    ['line:x,end', 'start', 'auto'], ['line:1.,end', 'start', 'auto'], ['line:70%,end line:20%', 'end', 'auto'],
    ['line:70%,end line:20%,bad', 'end', 'auto'], ['line:70%,end line:20%,center', 'center', 'auto'],
    ['position:30%,line-left', 'start', 'line-left'], ['position:30%,center', 'start', 'center'],
    ['position:30%,auto', 'start', 'auto'], ['position:30%,left', 'start', 'auto'], ['position:30,line-left', 'start', 'auto'], ['position:130%,line-right', 'start', 'auto'],
    ['position:30%,line-right position:40%', 'start', 'line-right'], ['align:end size:50% vertical:rl', 'start', 'auto']])
    assert.deepEqual({...one(settings)}, {lineAlign, positionAlign}, settings);
  // Timestamps the browser takes (spaces around the arrow optional), and lines it does not take as a cue's timings.
  assert.deepEqual(Object.keys(read('WEBVTT\n\n00:01.000 --> 00:02.000\na\n\n00:60.000 --> 00:61.000\nb\n\n' +
    '1:00.000 --> 2:00.000\nc\n\n00:00:01.000-->00:00:02.000\nd\n\n123:00:00.000 --> 123:00:01.000\ne\n\n' +
    '00:01.00 --> 00:02.000\nf\n').cues), ['1000>2000 \na', '1000>2000 \nd', '442800000>442801000 \ne']);
  // Two cues that share a key but not their alignments: neither is known.
  assert.deepEqual(read('WEBVTT\n\n00:00:01.000 --> 00:00:02.000 line:50%,end\nx\n\n00:00:01.000 --> 00:00:02.000 line:50%\nx\n').cues,
    {'1000>2000 \nx': null});
  assert.deepEqual(read('WEBVTT\n\n00:00:01.000 --> 00:00:02.000 line:50%,end\nx\n\n00:00:01.000 --> 00:00:02.000 line:60%,end\nx\n').cues,
    {'1000>2000 \nx': {lineAlign: 'end', positionAlign: 'auto'}});
});

test('a style sheet\'s encoding as the browser decodes it: a BOM, else its type\'s charset, else its @charset, else its parent\'s or the page\'s', () => {
  const L = processingLogic();
  const bytes = text => Uint8Array.from(text, c => c.charCodeAt(0));
  for (const [name, data, type, environment, encoding] of [
    ['a UTF-8 BOM over the type\'s charset', [0xEF, 0xBB, 0xBF, 0x61], 'text/css; charset=windows-1252', 'windows-1252', 'utf-8'],
    ['a UTF-16 BOM', [0xFF, 0xFE, 0x61, 0], 'text/css', null, 'utf-16le'], ['a UTF-16BE BOM', [0xFE, 0xFF, 0, 0x61], 'text/css', null, 'utf-16be'],
    ['the type\'s charset', bytes('a{}'), 'text/css; charset="ISO-8859-1"', 'utf-8', 'windows-1252'],
    ['the type\'s charset over @charset', bytes('@charset "utf-8"; a{}'), 'text/css;charset=windows-1251', null, 'windows-1251'],
    ['@charset', bytes('@charset "iso-8859-1"; a{}'), 'text/css', 'utf-8', 'windows-1252'],
    ['a UTF-16 @charset read as UTF-8', bytes('@charset "utf-16"; a{}'), 'text/css', 'windows-1252', 'utf-8'],
    ['an unknown label: the next', bytes('a{}'), 'text/css; charset=none-such', 'windows-1252', 'windows-1252'],
    ['the parent\'s or the page\'s', bytes('a{}'), 'text/css', 'windows-1252', 'windows-1252'],
    ['nothing says', bytes('a{}'), 'text/css', null, 'utf-8'],
    ['@charset not at the start', bytes(' @charset "iso-8859-1"; a{}'), 'text/css', null, 'utf-8']])
    assert.equal(L.cssEncoding(new Uint8Array(data), type, environment), encoding, name);
});

test('a file cue\'s box takes the alignments its file gives where the browser gives the page none', () => {
  const L = processingLogic();
  const file = {lineAlign: 'end', positionAlign: 'line-left'};
  const box = (cue, f) => { const b = L.cueBox(cue, 'ltr', 0, f); return [b.left, b.size, b.lineAlign]; };
  assert.deepEqual(box(vttCue({snapToLines: false, line: 70, position: 30, size: 40})), [10, 40, 'start']);
  assert.deepEqual(box(vttCue({snapToLines: false, line: 70, position: 30, size: 40}), file), [30, 40, 'end']);
  // The browser's own, where it gives them, over the file's.
  assert.deepEqual(box(vttCue({snapToLines: false, line: 70, position: 30, size: 40, lineAlign: 'center', positionAlign: 'center'},
    ['lineAlign', 'positionAlign']), file), [10, 40, 'center']);
});

test('the browser draws the cues of subtitles and captions that show, and reads their text\'s direction', () => {
  const L = processingLogic();
  for (const [kind, mode, drawn] of [['subtitles', 'showing', true], ['captions', 'showing', true],
    ['subtitles', 'hidden', false], ['captions', 'disabled', false], ['descriptions', 'showing', false],
    ['chapters', 'showing', false], ['metadata', 'showing', false]])
    assert.equal(L.drawnTrack({kind, mode}), drawn, `${kind} ${mode}`);
  for (const [text, direction] of [['שלום hello', 'rtl'], ['hello שלום', 'ltr'], ['12. مرحبا', 'rtl'], ['— 漢字', 'ltr'],
    ['\u200fhello', 'rtl'], ['\u200eשלום', 'ltr'], ['1, 2.', 'ltr'], ['', 'ltr']])
    assert.equal(L.textDirection(text), direction, text);
});

test('a cue\'s box is the one Chrome and Edge lay out before moving it off others', () => {
  const L = processingLogic();
  const box = (settings, before = 0, direction = 'ltr', gives = []) => {
    const b = L.cueBox(vttCue(settings, gives), direction, before);
    return [b.writingMode, b.textAlign, b.left, b.top, b.size, b.line, b.vertical];
  };
  // Measured in Chrome 159 and Edge 158 (docs/dev/browser-processing.md, "The browser's subtitles").
  assert.deepEqual(box({}), ['horizontal-tb', 'center', 0, 0, 100, -1, false], 'the bottom line');
  assert.deepEqual(box({}, 2), ['horizontal-tb', 'center', 0, 0, 100, -3, false], 'under the tracks ahead of its own');
  assert.deepEqual(box({line: 0, align: 'start', position: 10, size: 40}), ['horizontal-tb', 'start', 10, 0, 40, 0, false]);
  assert.deepEqual(box({line: 50, snapToLines: false, align: 'end'}), ['horizontal-tb', 'end', 0, 50, 100, null, false]);
  assert.deepEqual(box({line: 'auto', snapToLines: false}), ['horizontal-tb', 'center', 0, 100, 100, null, false]);
  assert.deepEqual(box({line: -5, snapToLines: false}), ['horizontal-tb', 'center', 0, 100, 100, null, false]);
  assert.deepEqual(box({line: 120, snapToLines: false}), ['horizontal-tb', 'center', 0, 100, 100, null, false]);
  assert.deepEqual(box({line: 40, snapToLines: false, position: 50, size: 50}), ['horizontal-tb', 'center', 25, 40, 50, null, false]);
  assert.deepEqual(box({position: 80, align: 'left'}), ['horizontal-tb', 'left', 80, 0, 20, -1, false]);
  assert.deepEqual(box({position: 30, align: 'right'}), ['horizontal-tb', 'right', 0, 0, 30, -1, false]);
  assert.deepEqual(box({align: 'end'}), ['horizontal-tb', 'end', 0, 0, 100, -1, false]);
  assert.deepEqual(box({vertical: 'rl', line: 0, align: 'start'}), ['vertical-rl', 'start', 0, 0, 100, 0, true]);
  assert.deepEqual(box({vertical: 'lr', position: 20, size: 30}), ['vertical-lr', 'center', 0, 5, 30, -1, true]);
  assert.deepEqual(box({line: 40, snapToLines: false, vertical: 'lr'}), ['vertical-lr', 'center', 40, 0, 100, null, true]);
  // Right-to-left text aligned at its start or end: the start is the line's right (reproduced in both browsers); a cue
  // there with no room has no width, and the browser shows nothing.
  assert.deepEqual(box({align: 'start', size: 40}, 0, 'rtl'), ['horizontal-tb', 'start', 0, 0, 0, -1, false]);
  assert.deepEqual(box({align: 'end', position: 30, size: 40}, 0, 'rtl'), ['horizontal-tb', 'end', 30, 0, 40, -1, false]);
  assert.deepEqual(box({align: 'start', position: 70, size: 40}, 0, 'rtl'), ['horizontal-tb', 'start', 30, 0, 40, -1, false]);
  assert.deepEqual(box({align: 'end', size: 40}, 0, 'rtl'), ['horizontal-tb', 'end', 100, 0, 0, -1, false]);
  assert.deepEqual(box({align: 'start', position: 20, size: 30}, 0, 'rtl'), ['horizontal-tb', 'start', 0, 0, 20, -1, false]);
  // A position alignment the browser gives counts; one the page set on a VTTCue that has none is the page's own.
  assert.deepEqual(box({position: 30, positionAlign: 'line-left', size: 40}, 0, 'ltr', ['positionAlign']),
    ['horizontal-tb', 'center', 30, 0, 40, -1, false]);
  assert.deepEqual(box({position: 30, positionAlign: 'line-left', size: 40}), ['horizontal-tb', 'center', 10, 0, 40, -1, false]);
  assert.deepEqual(box({position: 70, positionAlign: 'line-right', size: 40}, 0, 'ltr', ['positionAlign']),
    ['horizontal-tb', 'center', 30, 0, 40, -1, false]);
  assert.equal(L.cueBox(vttCue({snapToLines: false, line: 70, lineAlign: 'end'}, ['lineAlign']), 'ltr', 0).lineAlign, 'end');
  assert.equal(L.cueBox(vttCue({snapToLines: false, line: 70, lineAlign: 'end'}), 'ltr', 0).lineAlign, 'start');
});

test('a cue the layer cannot place as the browser does: one in a region, or no WebVTT cue', () => {
  const L = processingLogic();
  for (const [settings, placeable, what] of [[{}, true, 'the usual cue'], [{align: 'start', position: 10}, true, 'positioned'],
    [{line: 85, snapToLines: false}, true, 'on a percentage line'], [{region: {id: 'r'}}, false, 'in a region'],
    [{getCueAsHTML: undefined}, false, 'not a WebVTT cue']])
    assert.equal(L.cuePlaceable(vttCue(settings)), placeable, what);
});

test('the browser moves a snap-to-lines cue off the cues shown and into the picture\'s box, else leaves it out', () => {
  const L = processingLogic();
  const area = {width: 640, height: 360}, line = (y, h = 22, x = 0, w = 640) => ({x, y, width: w, height: h});
  const at = (box, step, n, others = [], vertical = false, flipped = false) => L.snapPosition(box, step, n, area, vertical, flipped, others);
  // Chrome's own, with its step of 22: A at the bottom, a two-line cue above it, a third above both.
  assert.equal(at(line(0), 22, -1), 338);
  assert.equal(at(line(0, 44), 22, -1, [line(338)]), 294);
  assert.equal(at(line(0), 22, -1, [line(338), line(294, 44)]), 272);
  assert.equal(at(line(0, 66, 64, 256), 22, 0), 0, 'line 0: the top');
  assert.equal(at(line(0), 22, 2.4), 44, 'its line rounded');
  assert.equal(at(line(0), 22, 2.5), 66, 'a half rounded up');
  assert.equal(at(line(0), 22, -2.6), 294, 'from the bottom, rounded');
  assert.equal(at(line(0, 22, 0, 200), 22, -1, [line(338, 22, 300, 200)]), 338, 'beside another, it keeps its line');
  // Downwards from line 13 into another cue, to the bottom edge, then upwards from line 13 past it.
  assert.equal(at(line(0), 22, 13, [line(280, 80)]), 242);
  assert.equal(at(line(0), 22, 0, [line(0, 100)]), 110, 'down off a cue at the top');
  assert.equal(at(line(0), 22, -1, [line(0, 360, 600, 40)]), null, 'no free place: left out');
  assert.equal(at(line(0, 400), 22, -1), null, 'taller than the box: left out');
  // Vertical text: across the picture, from the right where its lines go right to left.
  assert.equal(at(line(0, 360, 0, 29), 29, 0, [], true, true), 611, 'vertical-rl at line 0: the right edge');
  assert.equal(at(line(0, 360, 0, 29), 29, 0, [], true, false), 0, 'vertical-lr at line 0: the left edge');
  assert.equal(at(line(0, 360, 0, 29), 29, -1, [], true, false), 611, 'vertical-lr at the last line');
  assert.equal(at(line(0, 360, 0, 29), 29, 0, [line(0, 360, 611, 29)], true, true), 582, 'beside the first');
  assert.equal(at(line(0, 360, 0, 58), 29, 1, [], true, true), 553, 'two lines on line 1: from the second line in');
  assert.equal(at(line(0), 0, -1), 0, 'no line: where it is');
  assert.equal(at(line(0), NaN, -1), 0, 'no line size: where it is');
  // A crafted line number far off: from the browser's limit of 2^25 px, back into the box on its grid of lines, at
  // once.
  assert.equal(at(line(0), 22, -1e9), 20);
  assert.equal(at(line(0), 22, 1e9), 317.984375);
  assert.equal(at(line(0), 22, -1e5), 338 - 22 * Math.floor(338 / 22), 'inside the limit: the line\'s own grid');
  for (const n of [-1e9, 1e9]) {
    // Each place the search tries is a copy of the box: counted by its reads.
    let tried = 0;
    const box = Object.defineProperty(line(0), 'x', {get: () => { tried++; return 0; }, enumerable: true});
    assert.equal(at(box, 1, n), n < 0 ? 0 : 337.984375);
    assert.equal(tried, 1, `a crafted line number (${n}): the first line in the box, at once`);
  }
});

test('the browser moves a cue placed by percentage to the nearest free place, the topmost then leftmost of equals', () => {
  const L = processingLogic();
  const area = {width: 640, height: 360}, box = (x, y, width = 320, height = 22) => ({x, y, width, height});
  const place = (...args) => ({...L.freePlace(...args)});
  // Chrome's own: one at 40 %, one at 41 % below it.
  assert.deepEqual(place(box(160, 147.6), 'start', area, false, [box(160, 144)]), box(160, 166));
  assert.deepEqual(place(box(160, 180), 'start', area, false, []), box(160, 180), 'free: where it is');
  assert.deepEqual(place(box(160, 180), 'center', area, false, []), box(160, 169), 'by its middle');
  assert.deepEqual(place(box(160, 180), 'end', area, false, []), box(160, 158), 'by its end');
  assert.deepEqual(place(box(100, 0, 29, 360), 'center', area, true, []), box(85.5, 0, 29, 360), 'vertical: across');
  assert.deepEqual(place(box(160, 352), 'start', area, false, []), box(160, 338), 'into the box');
  assert.deepEqual(place(box(160, 170), 'start', area, false, [box(0, 180, 640, 0)]), box(160, 170), 'an empty cue: no obstacle');
  assert.deepEqual(place(box(160, 150), 'start', area, false, [box(160, 144)]), box(160, 166), 'the nearer side');
  assert.deepEqual(place(box(160, 160), 'start', area, false, [box(160, 144)]), box(160, 166));
  assert.deepEqual(place(box(160, 150), 'start', area, false, [box(0, 144, 640, 22), box(0, 166, 640, 22)]), box(160, 122),
    'up where below is taken');
  assert.deepEqual(place(box(100, 150, 100), 'start', area, false, [box(0, 140, 640, 40)]), box(100, 180, 100),
    'the nearest: 30 down before 32 up');
  assert.deepEqual(place(box(160, 100, 320, 160), 'start', area, false, [box(0, 0, 640, 360)]), box(160, 100, 320, 160),
    'nowhere free: where it was');
  // Equal distances, 30 down found first and 30 up: the topmost.
  assert.deepEqual(place(box(100, 100, 40, 20), 'start', area, false, [box(0, 115, 640, 15), box(0, 90, 640, 10)]),
    box(100, 70, 40, 20));
});

test('the rules\' small parts: the browser\'s kept percentage, a WebVTT timestamp, and the page\'s selectors', () => {
  const L = processingLogic();
  // The browser keeps a moved cue's place as a percentage in 1/64 %, rounded down: 338 px of 360 is 93.875 %.
  assert.equal(L.layoutPercent(338, 360), 93.875);
  assert.equal(L.layoutPercent(22, 360), 6.109375);
  assert.equal(L.layoutPercent(180, 360), 50);
  assert.equal(L.layoutPercent(337.9375, 360), 93.859375);
  assert.equal(L.cueTime('00:00:00.500'), 0.5);
  assert.equal(L.cueTime('01:02.250'), 62.25);
  assert.equal(L.cueTime('01:00:01.000'), 3601);
  assert.deepEqual([...L.cueSelectors('a, #v::cue, .x ::cue(b), :is(.a, .b) video::cue, ::cue, div > ::cue')],
    ['#v', '.x *', ':is(.a, .b) video', '*', 'div > *']);
  assert.deepEqual([...L.cueSelectors('video::-webkit-media-text-track-container, .p video::-webkit-media-text-track-display')],
    ['video', '.p video']);
  assert.deepEqual([...L.cueSelectors('video::cue(v[voice="a, b"]), [title="x::cue"] ~ video::cue')], ['video', '[title="x::cue"] ~ video']);
  assert.deepEqual([...L.cueSelectors('video, video::before, .cue, .cue-x::after')], []);
  // A nested rule's selectors: `&` is the parent's, written or implied.
  assert.equal(L.nestedSelectors('& video::cue', '#box'), ':is(#box) video::cue');
  assert.equal(L.nestedSelectors('video::cue, & > video::cue', '.p, .q'), ':is(.p, .q) video::cue, :is(.p, .q) > video::cue');
});

test('the subtitles\' style: Windows\' caption style as the browser maps it, where every source is known', () => {
  const L = processingLogic();
  const values = settings => ({fontColor: 0, fontOpacity: 0, fontSize: 0, fontStyle: 0, fontEffect: 0, backgroundColor: 0,
    backgroundOpacity: 0, regionColor: 0, regionOpacity: 0, ...settings});
  const style = (windows, page = 'none') => JSON.parse(JSON.stringify(L.cueStyle(windows, page)));
  // Windows' default theme as it saves it: Tahoma, white, black at 75 %, at the box's size, no edge; the window clear.
  assert.deepEqual(style(values({fontColor: 1, fontOpacity: 1, fontSize: 2, fontStyle: 4, fontEffect: 1, backgroundColor: 2,
    backgroundOpacity: 2, regionColor: 2, regionOpacity: 4})), {style: {display: 'inline', unicodeBidi: 'isolate', lineHeight: 'normal',
    backgroundColor: 'rgba(0,0,0,0.7490196078431373)', fontFamily: 'Tahoma', fontVariant: 'normal', fontSize: '100%',
    textShadow: 'none', color: 'rgba(255,255,255,1)'}});
  // Every value at Windows' default: the browser's own video::cue (its sans-serif, black at 80 %).
  assert.deepEqual(style(values({})), {style: {display: 'inline', unicodeBidi: 'isolate', lineHeight: 'normal',
    backgroundColor: 'rgba(0, 0, 0, 0.8)'}});
  // Large yellow small capitals at 75 %, raised, on blue at 25 %.
  assert.deepEqual(style(values({fontColor: 6, fontOpacity: 2, fontSize: 4, fontStyle: 7, fontEffect: 2, backgroundColor: 5,
    backgroundOpacity: 3})), {style: {display: 'inline', unicodeBidi: 'isolate', lineHeight: 'normal',
    backgroundColor: 'rgba(0,0,255,0.25098039215686274)',
    fontFamily: 'Tahoma', fontVariant: 'small-caps', fontSize: '200%',
    textShadow: '-1px 0px 0px silver, 0px -1px 0px silver, 1px 1px 0px black, 2px 2px 0px black, 3px 3px 0px black',
    color: 'rgba(255,255,0,0.7490196078431373)'}});
  // A window colour that is not see-through takes the background's place (the browser's rule); a clear one does not.
  assert.equal(style(values({backgroundColor: 2, regionColor: 3, regionOpacity: 1})).style.backgroundColor, 'rgba(255,0,0,1)');
  assert.equal(style(values({backgroundColor: 2, backgroundOpacity: 1, regionColor: 3, regionOpacity: 4})).style.backgroundColor,
    'rgba(0,0,0,1)');
  for (const [set, property, value] of [[{fontStyle: 1}, 'fontFamily', 'Courier New'], [{fontStyle: 2}, 'fontFamily', 'Times New Roman'],
    [{fontStyle: 3}, 'fontFamily', 'Consolas'], [{fontStyle: 5}, 'fontFamily', 'Segoe Print'], [{fontStyle: 6}, 'fontFamily', 'Segoe Script'],
    [{fontSize: 1}, 'fontSize', '50%'], [{fontSize: 3}, 'fontSize', '150%'],
    [{fontEffect: 3}, 'textShadow', '1px 1px 0px silver, 0px 1px 0px silver, -1px -1px 0px black, -1px 0px 0px black'],
    [{fontEffect: 4}, 'textShadow', '0px 0px 4px black, 0px 0px 4px black, 0px 0px 4px black, 0px 0px 4px black'],
    [{fontEffect: 5}, 'textShadow', '0px 0px 2px rgba(0, 0, 0, 0.5), 2px 2px 2px black'],
    [{fontColor: 3, fontOpacity: 4}, 'color', 'rgba(255,0,0,0)'], [{fontColor: 4}, 'color', 'rgba(0,255,0,1)'],
    [{fontColor: 7}, 'color', 'rgba(255,0,255,1)'], [{fontColor: 8}, 'color', 'rgba(0,255,255,1)']])
    assert.equal(style(values(set)).style[property], value, JSON.stringify(set));
  // A source not known: no style, and the reason.
  assert.deepEqual(style(null), {reason: 'captions'});
  assert.deepEqual(style(values({}), 'styled'), {reason: 'captions-style'});
  assert.deepEqual(style(values({}), 'unknown'), {reason: 'captions-unread'});
});

// Windows' default caption theme as Windows saves it (caption_style.py's values).
const WINDOWS_THEME = {fontColor: 1, fontOpacity: 1, fontSize: 2, fontStyle: 4, fontEffect: 1, backgroundColor: 2,
  backgroundOpacity: 2, regionColor: 2, regionOpacity: 4};
// The content script on a page with one video, over fake WebGPU, VideoFrame and frame callbacks.
// `oom`: stages whose chain the fake device has no memory for; `slowTime`: ticks each timing takes;
// `runtime`: an extension runtime (the content script then loads stage scripts through it).
test("Playback info on other sites says what the page has, in the players' words and order", () => {
  const L = processingLogic();
  const page = {adapter: 'AMD Radeon RX 9070 XT', canvas: 'rgba16float'};
  const video = {width: 1920, height: 1080, display: [1920, 1080], rate: 24000 / 1001, speed: 1, format: 'NV12',
    fit: 'Auto · 1 step down', gpuMs: 4.21, frameMs: 41.708, gpuAt: null, shown: 'processed', compare: false};
  assert.deepEqual([...L.infoLines(page, video)], ['Input: 1920×1080 · 23.976 fps · 8-bit 4:2:0',
    'Fit to this GPU: Auto · 1 step down · 4.2 of 41.7 ms per frame at 23.976 fps', 'Output: SDR · 16-bit float',
    'Renderer: WebGPU · AMD Radeon RX 9070 XT']);
  // The source's own rate at any speed; Fit's budget and rate are the playback's; a time read at another size says so.
  assert.deepEqual([...L.infoLines(page, {...video, speed: 2, frameMs: 20.854, gpuAt: [3840, 2160]})].slice(0, 2),
    ['Input: 1920×1080 · 23.976 fps · 8-bit 4:2:0',
      'Fit to this GPU: Auto · 1 step down · 4.2 of 20.9 ms per frame at 47.952 fps · timed at 3840×2160']);
  // Pixels shown at another size than coded: the shown size, as the players say it.
  assert.equal(L.infoLines(page, {...video, display: [2560, 1080]})[0],
    'Input: 1920×1080 (shown 2560×1080) · 23.976 fps · 8-bit 4:2:0');
  assert.equal(L.infoLines(page, {...video, display: [1920, 1440]})[0],
    'Input: 1920×1080 (shown 1920×1440) · 23.976 fps · 8-bit 4:2:0');
  // Under Compare original the players' line takes Fit's place; the output is still the held picture's.
  assert.deepEqual([...L.infoLines(page, {...video, compare: true, shown: 'original'})],
    ['Input: 1920×1080 · 23.976 fps · 8-bit 4:2:0', 'Compare: original picture, effects off',
      'Output: SDR · 16-bit float', 'Renderer: WebGPU · AMD Radeon RX 9070 XT']);
  // No processed picture shown or held (the browser's own, HDR, protected video): no Output, no Renderer.
  assert.deepEqual([...L.infoLines(page, {...video, shown: null, fit: null})],
    ['Input: 1920×1080 · 23.976 fps · 8-bit 4:2:0']);
  // Only what is known: no size, rate or format read yet, no time, a browser that names no graphics card.
  assert.deepEqual([...L.infoLines({adapter: null, canvas: 'bgra8unorm'}, {width: 640, height: 360, display: null,
    rate: null, speed: 1, format: null, fit: 'Auto · measuring…', gpuMs: null, frameMs: null, shown: 'processed'})],
    ['Input: 640×360', 'Fit to this GPU: Auto · measuring…', 'Output: SDR · 8-bit', 'Renderer: WebGPU']);
  assert.deepEqual([...L.infoLines(page, {width: 0, height: 0, fit: null, shown: null})], []);
  // A time with no interval yet is not said; a time of 0 is.
  assert.equal(L.infoLines(page, {...video, frameMs: null})[1], 'Fit to this GPU: Auto · 1 step down');
  assert.equal(L.infoLines(page, {...video, rate: 25, frameMs: 40, gpuMs: 0, fit: 'Keep my choices · frames drop'})[1],
    'Fit to this GPU: Keep my choices · frames drop · 0.0 of 40.0 ms per frame at 25 fps');
  // The frame's pixel format as the players' Input line names a layout.
  assert.deepEqual(['I420', 'I420P10', 'I420AP12', 'NV12', 'I422', 'I422P12', 'I444P10', 'RGBA', 'BGRX', null, 'XYZ']
    .map(L.pixelLayout), ['8-bit 4:2:0', '10-bit 4:2:0', '12-bit 4:2:0', '8-bit 4:2:0', '8-bit 4:2:2', '12-bit 4:2:2',
    '10-bit 4:4:4', '8-bit RGB', '8-bit RGB', null, null]);
});

test("Playback info's rate is the source's own: its frames over their media time, whatever the playback speed", () => {
  const L = processingLogic();
  // Media times as the page reads them (whole microseconds), 13 frames at a rate.
  const at = (rate, n = 13) => Array.from({length: n}, (_, i) => Math.round(i / rate * 1e6) / 1e6);
  assert.equal(L.sourceRate(at(24000 / 1001)).toFixed(3), '23.976');
  // 59.94 and 29.97, where one frame's step alone reads 59.941 and 29.970.
  assert.equal(L.sourceRate(at(60000 / 1001)).toFixed(3), '59.940');
  assert.equal(L.sourceRate(at(30000 / 1001)).toFixed(3), '29.970');
  // A frame the page did not see: its step counts the frames it spans.
  assert.equal(L.sourceRate(at(24000 / 1001).filter((_, i) => i !== 6)).toFixed(3), '23.976');
  // A seek back and a step of a second or more are no frame steps; under three steps there is no rate.
  assert.equal(L.sourceRate([...at(25, 6), 0.1, 0.14, 0.18]).toFixed(3), '25.000');
  assert.equal(L.sourceRate([0, 0.04, 0.08]), null);
  assert.equal(L.sourceRate([0, 1.5, 3, 4.5, 6]), null);
});

test('a shot or a pair that cannot be made says why, in the players\' words', () => {
  const L = processingLogic();
  assert.equal(L.shotFailed('gpu-memory'), 'Screenshot failed · not enough GPU memory');
  assert.equal(L.shotFailed('controls', true),
    "Screenshot pair failed (both) · the browser's own video controls would be covered");
  assert.equal(L.shotFailed(null, true), 'Screenshot pair failed (both) · no processed picture now');
});

test("a shot's file is named as the players name a web video's: its title, else its address, then the time", () => {
  const L = processingLogic();
  assert.equal(L.shotName('Clip: one/two ', 'https://a.example/v', 83.4567), 'Clip one two 0-01-23.457.png');
  assert.equal(L.shotName('Clip', 'https://a.example/v', 3723.5, ' original'), 'Clip 1-02-03.500 original.png');
  // No title, or the address as the title: the host and the last part of the path, read as UTF-8, its extension off.
  assert.equal(L.shotName('', 'https://A.example/films/caf%C3%A9.mp4/', 0), 'a.example · café 0-00-00.000.png');
  assert.equal(L.shotName('https://a.example/', 'https://a.example/', 0), 'a.example 0-00-00.000.png');
  assert.equal(L.shotName(' ', 'http://[::1]:8080/a.b.mp4', 0), '1 · a.b 0-00-00.000.png');
  // At most 70 characters (one outside the BMP counts once), spaces and dots at the ends dropped; none left: Stream.
  assert.equal(L.shotName('x'.repeat(69) + '😀tail', 'https://a.example/', 1), 'x'.repeat(69) + '😀 0-00-01.000.png');
  assert.equal(L.shotName('.. a ..', 'https://a.example/', 1), 'a 0-00-01.000.png');
  assert.equal(L.shotName('?*', 'https://a.example/', 1), 'Stream 0-00-01.000.png');
  // A millisecond halfway goes to the even one, as Python's round(); before the start is the start.
  assert.equal(L.shotName('a', 'u', 0.0625), 'a 0-00-00.062.png');
  assert.equal(L.shotName('a', 'u', 0.1875), 'a 0-00-00.188.png');
  assert.equal(L.shotName('a', 'u', -3), 'a 0-00-00.000.png');
});

function processingPage({origin = 'https://video.example', site = {on: true, deband: 'quality'}, gpu = true, frameError = null, transfer = 'bt709',
  space = null,
  mediaKeys = null, cost = {deband: 3, levels: 0.5, restore: 6, double: 9, sharpen: 2, denoise: 4}, square = true, gates = {},
  size = [1920, 1080], rect = [640, 360], double = false, oom = [], slowTime = 0, slowCreate = 0, runtime = null,
  stages = ['deband', 'restore'], canvasFormats = null, screen = null, textureMost = 8192, slowAbove = null,
  bindingMost = undefined, windows = WINDOWS_THEME, fetch = null, scripts = null} = {}) {
  const dom = new JSDOM('<html><body><div id="box" style="position:relative"><video></video></div></body></html>',
    {url: `${origin}/watch`, runScripts: 'outside-only'});
  const w = dom.window, video = w.document.querySelector('video');
  const local = {sites: {[origin]: site}, gates: {...gates}};
  const changed = [];
  const counts = {submits: 0, created: [], timed: [], destroyed: 0, inflight: 0, maxInflight: 0, creating: 0,
    maxCreating: 0, configured: [], formats: [], timeOptions: [], views: [], targets: [], sources: [], pictures: [],
    frames: [], shotScopes: []};
  let frameCallback = null, ready = 4, tracks = [], rate = 1, time = 0, paused = true;
  // `drawError`: the chain's draw makes a validation error; `shotError`: the error a shot's canvas makes
  // ('out-of-memory', 'validation'); `onEncode`: called as a picture is made a PNG.
  const state = {frameError, transfer, space, rect, drawError: false, shotError: null, onEncode: null};
  Object.defineProperty(video, 'readyState', {get: () => ready});
  Object.defineProperty(video, 'videoWidth', {get: () => size[0]});
  Object.defineProperty(video, 'videoHeight', {get: () => size[1]});
  Object.defineProperty(video, 'mediaKeys', {get: () => mediaKeys, configurable: true});
  // The video's text tracks (`setTracks`); every video of the page has a list that takes listeners.
  const noTracks = Object.assign([], {addEventListener() {}, removeEventListener() {}}), trackListeners = [];
  const trackList = list => Object.assign(list, {addEventListener: (type, fn) => trackListeners.push([type, fn]),
    removeEventListener: (type, fn) => trackListeners.splice(trackListeners.findIndex(l => l[0] === type && l[1] === fn) >>> 0, 1)});
  Object.defineProperty(w.HTMLMediaElement.prototype, 'textTracks', {get() { return this === video ? trackList(tracks) : noTracks; }});
  Object.defineProperty(video, 'playbackRate', {get: () => rate, set: r => { rate = r; }});
  Object.defineProperty(video, 'currentTime', {get: () => time, set: t => { time = t; }});
  Object.defineProperty(video, 'paused', {get: () => paused, configurable: true});
  // The subtitles' layer keeps its shadow root closed: the test reads it here.
  const shadows = new Map(), attach = w.Element.prototype.attachShadow;
  w.Element.prototype.attachShadow = function (init) { const root = attach.call(this, init); shadows.set(this, root); return root; };
  // `rect`: [width, height, left, top], CSS pixels (left and top 0 when left out).
  video.getBoundingClientRect = () => {
    const [width, height, left = 0, top = 0] = state.rect;
    return {left, top, width, height, right: left + width, bottom: top + height};
  };
  video.requestVideoFrameCallback = cb => { frameCallback = cb; return 1; };
  video.cancelVideoFrameCallback = () => { frameCallback = null; };
  // `canvasFormats`: the formats the browser's WebGPU canvas takes (null: all); Firefox's takes no rgba16float.
  w.HTMLCanvasElement.prototype.getContext = () => ({configure({format}) {
    if (canvasFormats && !canvasFormats.includes(format))
      throw new w.TypeError(`Canvas texture format \`${format}\` is not yet supported.`);
    counts.configured.push(format);
  }, unconfigure() {}, getCurrentTexture: () => ({createView: () => ({})})});
  Object.defineProperty(w.navigator, 'gpu', {value: {getPreferredCanvasFormat: () => 'bgra8unorm'}, configurable: true});
  w.requestAnimationFrame = fn => setImmediate(fn);
  // `fetch`: the page's (pageFetch); none answers without it.
  w.fetch = fetch || (async () => { throw new w.TypeError('Failed to fetch'); });
  // The worker's read of another site's sheet from an opaque origin (processing-read, processing/read.js) stood in for by
  // the page's fetch too, with {via: 'worker'}.
  const readElsewhere = async url => {
    try {
      const answer = await w.fetch(url, {via: 'worker'}), bytes = new Uint8Array(await answer.arrayBuffer());
      return {ok: answer.ok, status: answer.status, type: answer.headers.get('content-type'),
        data: Buffer.from(bytes).toString('base64')};
    } catch { return null; }
  };
  // Chrome makes a style element's sheet in a document of its own (tests/test_browser_processing_gpu.py, the sheets read
  // again), JSDOM only in a window's: one stands in.
  w.document.implementation.createHTMLDocument = () => new JSDOM('').window.document;
  w.IntersectionObserver = class { observe() {} disconnect() {} };
  const observers = [];
  w.ResizeObserver = class { constructor(fn) { this.fn = fn; observers.push(this); } observe() {} disconnect() { this.off = true; } };
  w.VideoFrame = class {
    constructor() {
      if (state.frameError) { const e = new Error(state.frameError); e.name = state.frameError; throw e; }
      if (ready < 2) { const e = new Error('no current frame'); e.name = 'InvalidStateError'; throw e; }
      this.colorSpace = state.space || {matrix: 'bt709', primaries: 'bt709', transfer: state.transfer, fullRange: false};
      this.format = 'NV12';
      this.visibleRect = {x: 0, y: 0, width: size[0], height: size[1]};
      this.displayWidth = square ? size[0] : size[0] * 0.75;
      this.displayHeight = size[1];
      this.closed = false;
      counts.frames.push(this);
    }
    // As the browser's: a closed frame has no size or format.
    close() { Object.assign(this, {closed: true, format: null, displayWidth: 0, displayHeight: 0}); }
  };
  // What a shot makes: pictures in memory, a WebGPU one (its configuration, its picture as a bitmap) or a 2D one that
  // records what was drawn into it; a picture's PNG is its record.
  w.OffscreenCanvas = class {
    constructor(width, height) {
      Object.assign(this, {width, height, calls: [], configured: null});
      counts.pictures.push(this);
    }
    getContext(kind) {
      if (kind === 'webgpu') return {configure: c => {
        // Whether the shot's own scopes were pushed in this run of the page's script (no await in between).
        counts.shotScopes.push(scopes.slice(-2).every(s => s.fresh));
        if (state.shotError) raise(state.shotError, state.shotError.replace(/-/g, ' '));
        this.configured = c;
      }, getCurrentTexture: () => ({createView: () => ({canvas: this})})};
      return {drawImage: (...args) => this.calls.push(['drawImage', ...args])};
    }
    transferToImageBitmap() { return {bitmap: this}; }
    async convertToBlob(options) {
      state.onEncode?.();
      const record = JSON.stringify([options.type, this.width, this.height,
        this.calls.map(c => c[1]?.bitmap ? 'canvas' : 'frame')]);
      return {arrayBuffer: async () => new TextEncoder().encode(record).buffer};
    }
  };
  w.chrome = {storage: {local: {get: async keys => {
    const out = {};
    for (const k of Array.isArray(keys) ? keys : [keys]) if (k in local) out[k] = JSON.parse(JSON.stringify(local[k]));
    return out;
  }, set: async obj => Object.assign(local, JSON.parse(JSON.stringify(obj)))}, onChanged: {addListener: fn => changed.push(fn)}}};
  // `windows`: the values of Windows' caption style the browser connection answers with (null: no answer).
  w.chrome.runtime = runtime || {sendMessage: async message =>
    message.type === 'processing-captions' && windows ? {ok: true, values: windows}
      : message.type === 'processing-read' ? readElsewhere(message.url) : {ok: false}};
  // Error scopes as WebGPU keeps them: a stack; an error goes to the innermost scope of its kind,
  // else to the device's uncapturederror listeners.
  const scopes = [], uncaptured = [];
  const raise = (filter, message) => {
    for (let i = scopes.length - 1; i >= 0; i--)
      if (scopes[i].filter === filter) { scopes[i].error ??= {message}; return; }
    for (const fn of uncaptured) fn({error: {message}, preventDefault() {}});
  };
  let lose = null;
  const device = {lost: new Promise(r => { lose = r; }), importExternalTexture: ({source}) => ({source}),
    queue: {submit: () => counts.submits++},
    createCommandEncoder: () => ({finish: () => ({})}),
    pushErrorScope: filter => {
      const scope = {filter, error: null, fresh: true};
      scopes.push(scope);
      queueMicrotask(() => { scope.fresh = false; });
    },
    popErrorScope: async () => scopes.pop().error,
    addEventListener: (type, fn) => { if (type === 'uncapturederror') uncaptured.push(fn); },
    limits: {maxTextureDimension2D: textureMost, maxStorageBufferBindingSize: bindingMost}};
  w.eval(read('processing/chain.js'));
  const real = w.LuxAcrisChain;
  w.LuxAcrisChain = {
    guarded: real.guarded,
    stagePlanes: real.stagePlanes,
    open: async () => gpu ? {device, features: [], info: {vendor: 'test', architecture: 'fake'}} : {error: 'no-webgpu'},
    create: (dev, info, stages, format) => {
      const names = stages.map(s => s.name);
      counts.created.push(names);
      counts.formats.push(format);
      if (names.some(n => oom.includes(n))) raise('out-of-memory', 'out of memory');
      return {names, output: stages.some(s => s.stage.shown === true), encode(encoder, source, kind, target, view) {
        counts.views.push(view);
        counts.targets.push(target);
        counts.sources.push([source, kind]);
        if (state.drawError) raise('validation', 'Invalid CommandBuffer');
      },
        destroy() { counts.destroyed++; }};
    },
    time: async (dev, chain, format, options) => {
      counts.timed.push(chain.names);
      counts.timeOptions.push(options);
      counts.inflight++;
      counts.maxInflight = Math.max(counts.maxInflight, counts.inflight);
      for (let i = 0; i < slowTime; i++) await settle();
      counts.inflight--;
      // `slowAbove`: a chain drawn wider than this many pixels takes 100 ms more. Restore luma only costs what
      // the test gives it, else as much as Restore (it then saves nothing).
      const slow = slowAbove && options?.size && options.size[0] > slowAbove ? 100 : 0;
      return chain.names.reduce((t, n) => t + (cost[n] ?? cost[n === 'restore-luma' ? 'restore' : n]), 0.5 + slow);
    },
  };
  // A stage's creation (its pipelines compiled) takes `slowCreate` ticks.
  const make = async () => {
    counts.creating++;
    counts.maxCreating = Math.max(counts.maxCreating, counts.creating);
    for (let i = 0; i < slowCreate; i++) await settle();
    counts.creating--;
    return {encode() {}, destroy() {}};
  };
  if (stages.includes('deband')) w.LuxAcrisDeband = {create: make};
  if (stages.includes('denoise')) {
    w.eval(read('processing/denoise.js'));
    w.LuxAcrisDenoise.create = make;
  }
  if (stages.includes('restore')) {
    w.eval(read('processing/restore.js'));
    w.LuxAcrisRestore.create = make;
  }
  if (stages.includes('upscale')) w.LuxAcrisUpscale = {create: make};
  if (stages.includes('downscale')) w.LuxAcrisDownscale = {create: make, minimum: 0.1429};
  if (stages.includes('sharpen')) w.LuxAcrisSharpen = {create: async () => ({shown: true, encode() {}, destroy() {}}),
    available: () => null};
  // `screen`: [width, height, devicePixelRatio] of the screen the page is on (the test may change it).
  if (screen) {
    Object.defineProperty(w.screen, 'width', {get: () => screen[0], configurable: true});
    Object.defineProperty(w.screen, 'height', {get: () => screen[1], configurable: true});
    Object.defineProperty(w, 'devicePixelRatio', {get: () => screen[2], configurable: true});
  }
  if (double) w.LuxAcrisDouble = {create: async () => ({doubles: true, encode() {}, destroy() {}}),
    activate: 1.6, available: () => null};
  w.eval(read('processing/logic.js'));
  const content = read('processing/content.js');
  w.eval(scripts === null ? content : content.replace(/const scripts = '[0-9a-f]*'/, `const scripts = '${scripts}'`));
  async function changeSites(sites) {
    local.sites = sites;
    for (const fn of changed) fn({sites: {newValue: sites}}, 'local');
    await flush();
  }
  return {dom, w, video, local, counts, origin, state, scopes, raise, observers, lose: () => lose({}),
    canvas: () => w.document.querySelector('canvas.luxacris-processing'),
    report: () => w.LuxAcrisProcessing.report(),
    shot: pair => w.LuxAcrisProcessing.shot(pair),
    setReady: r => { ready = r; },
    setMediaKeys: k => { mediaKeys = k; },
    setSize: s => { size = s; },
    setTracks: t => { tracks = t; },
    setTime: t => { time = t; },
    setPaused: value => { paused = value; },
    // The page turns a track on or off: the list's change event.
    // The page changes its tracks: the list's `type` event (change, addtrack, removetrack).
    trackChange: async (type = 'change') => {
      for (const [heard, fn] of [...trackListeners]) if (heard === type) fn(new w.Event(type));
      await flush();
    },
    captions: () => shadows.get(w.document.querySelector('div.luxacris-captions')),
    event: async name => { video.dispatchEvent(new w.Event(name)); await flush(); },
    // One presented frame at media time `t`.
    frame: async t => {
      const cb = frameCallback;
      frameCallback = null;
      cb?.(0, {mediaTime: t, width: size[0], height: size[1]});
      await flush();
    },
    changeSites,
    change: s => changeSites({[origin]: s}),
    clearGates: async () => {
      local.gates = {};
      for (const fn of changed) fn({gates: {newValue: {}}}, 'local');
      await flush();
    },
  };
}

test('a larger video box is eligible until its metadata shows it has no picture', async () => {
  const p = processingPage({site: {on:false}});
  try {
    await flush();
    const other = p.w.document.createElement('video');
    other.getBoundingClientRect = () => ({width:960, height:540});
    let ready = other.HAVE_NOTHING;
    Object.defineProperty(other, 'readyState', {get: () => ready});
    p.w.document.body.append(other);
    await p.change({on:true, brightness:1});
    assert.equal(p.report().video.width, 0);
    assert.equal(p.report().video.stages.levels, 'Waiting for the video…');
    ready = other.HAVE_METADATA;
    other.dispatchEvent(new p.w.Event('loadedmetadata'));
    await flush();
    assert.equal(p.canvas()?.previousElementSibling, p.video);
    assert.deepEqual([...p.report().video.running], ['levels']);
  } finally { p.dom.window.close(); }
});

test('processing draws over the main video only after the gate measured the chain', async () => {
  const p = processingPage({site: {on: true, deband: 'quality', contrast: 110}});
  try {
    await flush();
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['deband']);
    const keys = Object.keys(p.local.gates);
    assert.equal(keys.length, 1);
    assert.ok(keys.every(k => k.includes('1920x1080')));
    assert.ok(keys.some(k => k.endsWith('deband:quality+levels@640x360')), 'the size drawn, plane stages too');
    const c = p.canvas();
    assert.ok(c, 'a canvas over the video');
    assert.equal(p.video.nextSibling, c);
    assert.equal(c.style.pointerEvents, 'none');
    assert.equal(c.style.visibility, 'visible');
    assert.equal(c.style.width, '640px');
    assert.equal(c.style.height, '360px');
    const r = p.report();
    assert.equal(r.on, true);
    assert.equal(r.video.status, null);
    assert.equal(r.video.stages.deband, 'On');
    assert.equal(r.video.stages.levels, 'On');
    assert.deepEqual([...r.video.running], ['deband', 'levels']);
    const before = p.counts.submits;
    for (let i = 0; i < 5; i++) await p.frame(i / 25);
    assert.ok(p.counts.submits >= before + 5, 'one draw per presented frame');
    assert.equal(p.report().video.fps, 25);
  } finally { p.dom.window.close(); }
});

test('Compare original reveals the video and resumes the same measured chain while paused', async () => {
  const p = processingPage({site: {on: true, deband: 'quality', brightness: 5, double: 'on'}, rect: [1920,1080], double: true});
  try {
    await flush();
    const canvas = p.canvas(), toggle = p.w.LuxAcrisProcessing.toggleCompare;
    const resources = () => [p.counts.created.length, p.counts.destroyed, p.counts.timed.length, JSON.stringify(p.local)];
    const built = resources(), submits = p.counts.submits;
    assert.equal(canvas.style.visibility, 'visible');
    assert.ok(submits > 0);
    toggle();
    assert.equal(canvas.style.visibility, 'hidden');
    for (let i = 0; i < 5; i++) await p.frame(i / 25);
    await p.event('pause');
    const v = p.report().video;
    assert.equal(v.compare, true);
    assert.deepEqual([...v.running], []);
    assert.deepEqual({...v.stages}, {deband: 'Held while Compare original is on',
      double: 'On · Not needed (1:1)', levels: 'Held while Compare original is on'});
    assert.equal(v.fps, 25);
    assert.equal(canvas.style.visibility, 'hidden');
    assert.equal(p.counts.submits, submits);
    toggle();
    await flush();
    assert.equal(p.canvas(), canvas);
    assert.equal(canvas.style.visibility, 'visible');
    assert.ok(p.counts.submits > submits, 'a paused picture is drawn without another video frame');
    assert.deepEqual([...p.report().video.running], ['deband', 'levels']);
    assert.equal(p.report().video.compare, false);
    assert.deepEqual(resources(), built);
  } finally { p.dom.window.close(); }
});

// A shot's PNG as the fake's pictures record it: [type, width, height, what was drawn into it ('canvas': the GPU's
// picture, 'frame': the video's frame)].
const record = bytes => JSON.parse(new TextDecoder().decode(bytes));
// A value of the page's realm as plain data.
const plain = value => JSON.parse(JSON.stringify(value));

test("a shot is the processed picture the page shows, drawn for it from one frame, and a pair adds the page's own",
  async () => {
  const p = processingPage({site: {on: true, deband: 'quality', contrast: 110}, rect: [592, 333, 20, 30]});
  try {
    await flush();
    await p.frame(0.04);
    p.video.currentTime = 12.5;
    p.w.document.title = 'A film';
    // The clock goes on while the files are made: the name keeps the frame's time.
    p.state.onEncode = () => { p.video.currentTime += 1; };
    const frames = p.counts.frames.length, pictures = p.counts.pictures.length, submits = p.counts.submits;
    const shot = await p.shot(true);
    assert.deepEqual([shot.time, shot.title, shot.url], [12.5, 'A film', 'https://video.example/watch']);
    // One frame read for both pictures, closed after.
    assert.equal(p.counts.frames.length, frames + 1);
    const frame = p.counts.frames.at(-1);
    assert.equal(frame.closed, true);
    // The page's picture drawn for the shot, then the chain's picture of the frame read, with the draw's view, on a
    // canvas of the page canvas's size and format, which the browser drew into an 8-bit picture.
    assert.equal(p.counts.submits, submits + 2);
    const [drawn, made] = p.counts.views.slice(-2);
    assert.deepEqual(plain(made), plain(drawn));
    assert.equal(made.levels.contrast, 110, 'the levels with the chain');
    assert.deepEqual(p.counts.sources.at(-1), [{source: frame}, 'external']);
    assert.equal(p.counts.pictures.length, pictures + 3);
    const [gpu, processed, original] = p.counts.pictures.slice(pictures);
    assert.equal(p.counts.targets.at(-1).canvas, gpu);
    assert.deepEqual([gpu.width, gpu.height, gpu.configured.format, gpu.configured.alphaMode],
      [592, 333, 'rgba16float', 'opaque']);
    assert.deepEqual(processed.calls, [['drawImage', {bitmap: gpu}, 0, 0]]);
    assert.deepEqual(record(shot.processed), ['image/png', 592, 333, ['canvas']]);
    // The page's own picture: the browser draws the visible part of the same frame at that size.
    assert.deepEqual(record(shot.original), ['image/png', 592, 333, ['frame']]);
    const [, source, ...place] = original.calls[0];
    assert.equal(source, frame);
    assert.deepEqual(place.map(n => n + 0), [0, 0, 1920, 1080, 0, 0, 592, 333]);
    // A single shot: the processed picture alone; processing goes on as before.
    const single = await p.shot(false);
    assert.deepEqual(record(single.processed), ['image/png', 592, 333, ['canvas']]);
    assert.equal(single.original, undefined);
    assert.equal(p.counts.pictures.length, pictures + 5);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.deepEqual([...p.report().video.running], ['deband', 'levels']);
    // The media session's title before the document's (the players name a web video as the media controls show it).
    Object.defineProperty(p.w.navigator, 'mediaSession', {value: {metadata: {title: 'Episode 2'}}, configurable: true});
    assert.equal((await p.shot(false)).title, 'Episode 2');
  } finally { p.dom.window.close(); }
});

test("under Compare original a shot is the page's own picture, and a pair still holds both", async () => {
  const p = processingPage({site: {on: true, brightness: 5}});
  try {
    await flush();
    // Turned on while paused: what the page shows is known at once, with no next frame.
    p.w.LuxAcrisProcessing.toggleCompare();
    assert.equal(p.report().video.shown, 'original');
    const pictures = p.counts.pictures.length, submits = p.counts.submits;
    const single = await p.shot(false);
    assert.equal(single.processed, undefined);
    assert.deepEqual(record(single.original), ['image/png', 640, 360, ['frame']]);
    assert.equal(p.counts.pictures.length, pictures + 1);
    assert.equal(p.counts.submits, submits, 'no picture of the chain made');
    const pair = await p.shot(true);
    assert.deepEqual([record(pair.original)[3], record(pair.processed)[3]], [['frame'], ['canvas']]);
    assert.equal(p.counts.submits, submits + 1);
    assert.equal(p.canvas().style.visibility, 'hidden');
    p.w.LuxAcrisProcessing.toggleCompare();
    assert.equal(p.report().video.shown, 'processed');
  } finally { p.dom.window.close(); }
});

test("with the browser's subtitles drawn over the processed picture, a shot and a pair hold the picture without them; while they keep processing off, the shots and Playback info say so",
  async () => {
  const p = processingPage({site: {on: true, deband: 'quality'}});
  try {
    await flush();
    const track = textTrack([pageCue(p.w, 'a subtitle')]);
    p.setTracks([track]);
    await p.trackChange();
    await p.frame(0.04);
    const host = p.canvas().nextSibling, L = p.w.LuxAcrisLogic;
    assert.deepEqual([host.className, host.style.visibility, captionBoxes(p).map(b => b.textContent)],
      ['luxacris-captions', 'visible', ['a subtitle']]);
    const lines = () => { const r = plain(p.report()); return [...L.infoLines(r, r.video)].map(l => l.split(':')[0]); };
    assert.deepEqual(lines().filter(l => l === 'Output' || l === 'Renderer'), ['Output', 'Renderer']);
    // The shots: the chain's picture alone (the layer is no part of the canvas) and the video's frame.
    const pictures = p.counts.pictures.length;
    const pair = await p.shot(true);
    const [gpu, processed] = p.counts.pictures.slice(pictures);
    assert.deepEqual(processed.calls, [['drawImage', {bitmap: gpu}, 0, 0]], 'nothing drawn into it but the chain\'s picture');
    assert.deepEqual([record(pair.processed)[3], record(pair.original)[3]], [['canvas'], ['frame']]);
    assert.deepEqual([host.style.visibility, captionBoxes(p).length, p.report().video.shown], ['visible', 1, 'processed']);
    // A cue the layer cannot place: processing off while it shows, the shots refused with its reason, no Output or
    // Renderer in Playback info, the layer gone with the picture.
    track.cues = [...track.cues, pageCue(p.w, 'in a region', {region: {id: 'r'}})];
    await track.cuechange();
    await p.frame(0.08);
    assert.deepEqual([p.report().video.status, p.report().video.shown], ["Off · the subtitles' placement cannot be matched", null]);
    assert.deepEqual({...await p.shot(false)}, {error: "Screenshot failed · the subtitles' placement cannot be matched"});
    assert.deepEqual({...await p.shot(true)},
      {error: "Screenshot pair failed (both) · the subtitles' placement cannot be matched"});
    assert.deepEqual(lines().filter(l => l === 'Output' || l === 'Renderer'), []);
    assert.equal(host.style.visibility, 'hidden');
  } finally { p.dom.window.close(); }
});

test("the browser's subtitles with Fit to this GPU, a resize, Compare original and a picture not drawn: the layer stays over the chain the steps leave, takes the new size, and goes with the processed picture",
  async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'},
    cost: {restore: 30, 'restore-luma': 20, deband: 3}});
  p.w.LuxAcrisRestore.create = async () => ({encode() {}, destroy() {}});
  try {
    await flush();
    const track = textTrack([pageCue(p.w, 'a subtitle')]);
    p.setTracks([track]);
    await p.trackChange();
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    // Auto stepped Restore down to its luma net, timed while the subtitles showed.
    assert.deepEqual([[...p.report().video.running], p.report().video.status], [['restore-luma', 'deband'], null]);
    const host = p.canvas().nextSibling, frame = () => p.captions().firstChild;
    assert.deepEqual([host.style.visibility, captionBoxes(p).map(b => b.textContent), frame().style.fontSize],
      ['visible', ['a subtitle'], '18px']);
    // A new size: laid out again at it, over the canvas at its new place.
    p.state.rect = [960, 540];
    await p.event('resize');
    for (let i = 0; i < 3; i++) await p.frame(0.2 + i / 30);
    await flush();
    await p.frame(0.4);
    assert.deepEqual([host.style.width, frame().style.fontSize, host.style.visibility], ['960px', '27px', 'visible']);
    // Compare original: the page's own picture with the browser's own subtitles; the layer hidden, its cue followed.
    p.w.LuxAcrisProcessing.toggleCompare();
    await p.frame(0.5);
    assert.deepEqual([p.report().video.shown, host.style.visibility, captionBoxes(p).length], ['original', 'hidden', 1]);
    p.w.LuxAcrisProcessing.toggleCompare();
    await p.frame(0.6);
    assert.deepEqual([p.report().video.shown, host.style.visibility], ['processed', 'visible']);
    // No picture drawn (the video at no opacity): the layer goes with the canvas, and comes back with it.
    p.video.style.opacity = '0';
    await p.frame(0.7);
    assert.deepEqual([p.canvas().style.visibility, host.style.visibility], ['hidden', 'hidden']);
    p.video.style.opacity = '';
    await p.frame(0.8);
    assert.deepEqual([p.canvas().style.visibility, host.style.visibility], ['visible', 'visible']);
  } finally { p.dom.window.close(); }
});

test('a shot of a cropped picture takes the part the page shows, at the size it is drawn', async () => {
  // A 16:9 video covering a 4:3 box: the page shows its middle; at two device pixels per CSS pixel.
  const p = processingPage({site: {on: true, brightness: 5}, rect: [480, 360], screen: [1920, 1080, 2]});
  try {
    p.video.style.objectFit = 'cover';
    await p.event('resize');
    await flush();
    const pictures = p.counts.pictures.length;
    const shot = await p.shot(true);
    const [gpu, , original] = p.counts.pictures.slice(pictures);
    assert.deepEqual([gpu.width, gpu.height], [960, 720]);
    assert.deepEqual(record(shot.original).slice(1, 3), [960, 720]);
    const [, , ...place] = original.calls[0];
    assert.deepEqual(place.map(n => n + 0), [240, 0, 1440, 1080, 0, 0, 960, 720]);
  } finally { p.dom.window.close(); }
});

test('a shot is refused with the reason while no processed picture is shown, and its own GPU error stops nothing',
  async () => {
  const p = processingPage();
  try {
    await flush();
    assert.equal(p.report().video.shown, 'processed');
    // The browser's controls over the video: the reason the picture is not drawn.
    p.video.controls = true;
    await p.frame(0.04);
    assert.equal(p.report().video.shown, null);
    assert.deepEqual({...await p.shot(false)}, {error: "Screenshot failed · the browser's own video controls would be covered"});
    assert.deepEqual({...await p.shot(true)},
      {error: "Screenshot pair failed (both) · the browser's own video controls would be covered"});
    p.video.controls = false;
    await p.frame(0.08);
    // Held by Compare original, then covered: no shot offered.
    p.w.LuxAcrisProcessing.toggleCompare();
    p.video.controls = true;
    await p.frame(0.09);
    assert.equal(p.report().video.compare, true);
    assert.equal(p.report().video.shown, null);
    p.video.controls = false;
    p.w.LuxAcrisProcessing.toggleCompare();
    await p.frame(0.1);
    // Out of GPU memory, or an error, for the shot's own picture: said, and the picture goes on being drawn.
    let t = 0.1;
    for (const [error, said] of [['out-of-memory', 'not enough GPU memory'], ['validation', 'the GPU could not run it']]) {
      p.state.shotError = error;
      const before = p.counts.frames.length;
      assert.deepEqual({...await p.shot(true)}, {error: `Screenshot pair failed (both) · ${said}`});
      assert.equal(p.counts.frames.length, before + 1);
      assert.equal(p.counts.frames.at(-1).closed, true);
      p.state.shotError = null;
      await p.frame(t += 0.04);
      assert.equal(p.report().video.status, null);
      assert.equal(p.canvas().style.visibility, 'visible');
      assert.equal(p.scopes.length, 0, 'the scopes stay paired');
    }
    assert.ok(p.counts.shotScopes.length >= 2 && p.counts.shotScopes.every(Boolean),
      "the shot's GPU calls are made where its scopes are pushed");
    // A frame the browser does not let the page read: its reason.
    p.state.frameError = 'SecurityError';
    assert.deepEqual({...await p.shot(false)}, {error: "Screenshot failed · this site's video cannot be read"});
    p.state.frameError = null;
    // No current frame (a seek): no shot.
    p.setReady(1);
    assert.deepEqual({...await p.shot(false)}, {error: 'Screenshot failed · no processed picture now'});
    p.setReady(4);
    // A frame of another size than the chain was made for (the next frame starts again): no shot of the old chain.
    for (const size of [[1280, 1080], [1920, 800]]) {
      p.setSize(size);
      assert.deepEqual({...await p.shot(false)}, {error: 'Screenshot failed · no processed picture now'});
    }
    p.setSize([1920, 1080]);
    // A video that became protected, asked before its next frame: the draw the shot asks for finds it.
    p.setMediaKeys({});
    assert.deepEqual({...await p.shot(false)}, {error: 'Screenshot failed · protected video'});
    assert.equal(p.report().video.status, 'Off · protected video');
    p.setMediaKeys(null);
    // Nothing chosen: no chain, no shot.
    await p.change({on: true});
    assert.equal(p.report().video.shown, null);
    assert.deepEqual({...await p.shot(false)}, {error: 'Screenshot failed · no processed picture now'});
  } finally { p.dom.window.close(); }
});

test('no shot is offered of a chain being replaced, nor while Compare original holds none', async () => {
  // Each stage takes a while to make: a change back to a chain timed before keeps the one drawn until the new one is
  // made, under Compare original too.
  const p = processingPage({site: {on: true, deband: 'quality'}, slowCreate: 60});
  try {
    await flush(400);
    await p.change({on: true, deband: 'quality', brightness: 5});
    await flush(400);
    assert.deepEqual([...p.report().video.running], ['deband', 'levels']);
    p.w.LuxAcrisProcessing.toggleCompare();
    assert.equal(p.report().video.shown, 'original');
    await p.change({on: true, deband: 'quality'});
    assert.equal(p.report().video.compare, true);
    assert.equal(p.report().video.shown, null);
    assert.deepEqual({...await p.shot(false)}, {error: 'Screenshot failed · no processed picture now'});
    await flush(400);
    assert.equal(p.report().video.shown, 'original');
    assert.ok((await p.shot(false)).original);
  } finally { p.dom.window.close(); }
  // A stage that cannot be made while Compare original is on: nothing runs, nothing is held, no shot.
  const q = processingPage({site: {on: true, deband: 'quality'}, oom: ['restore']});
  try {
    await flush();
    q.w.LuxAcrisProcessing.toggleCompare();
    await q.change({on: true, restore: 'compressed'});
    await flush();
    const v = q.report().video;
    assert.equal(v.compare, true);
    assert.equal(v.stages.restore, 'Off · not enough GPU memory');
    assert.equal(v.shown, null);
  } finally { q.dom.window.close(); }
});

test("the report gives Playback info the source's size, rate and format, the drawn chain's time and the interval",
  async () => {
  const p = processingPage({site: {on: true, deband: 'quality', contrast: 110}, square: false});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 25);
    const page = p.report(), v = page.video;
    assert.equal(page.adapter, 'test fake');
    assert.equal(page.canvas, 'rgba16float');
    // Pixels not square: the size the frame is shown at beside its own.
    assert.deepEqual([v.width, v.height, [...v.display], v.format], [1920, 1080, [1440, 1080], 'NV12']);
    assert.deepEqual([v.rate.toFixed(3), v.speed, v.frameMs], ['25.000', 1, 40]);
  } finally { p.dom.window.close(); }
  const q = processingPage({site: {on: true, deband: 'quality', contrast: 110}});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await q.frame(i / 25);
    // The gate's timing of the chain drawn, timed at the size drawn (the fake's deband, 3, after 0.5).
    const v = q.report().video;
    assert.deepEqual([v.gpuMs, v.gpuAt, v.shown, [...v.display]], [3.5, null, 'processed', [1920, 1080]]);
    // At twice the speed: the source's rate stays, the interval halves.
    q.video.playbackRate = 2;
    q.video.dispatchEvent(new q.w.Event('ratechange'));
    for (let i = 5; i < 10; i++) await q.frame(i / 25);
    const fast = q.report().video;
    assert.deepEqual([fast.rate.toFixed(3), fast.speed, fast.frameMs.toFixed(3)], ['25.000', 2, '20.000']);
    // Held by Compare original: the time of the chain held.
    q.w.LuxAcrisProcessing.toggleCompare();
    await q.frame(0.44);
    assert.deepEqual([q.report().video.gpuMs, q.report().video.shown], [3.5, 'original']);
    q.w.LuxAcrisProcessing.toggleCompare();
    // A new source: what was read of the last one goes with it until its first frame is read.
    q.setSize([1280, 720]);
    q.video.dispatchEvent(new q.w.Event('loadstart'));
    const next = q.report().video;
    assert.deepEqual([next.width, next.height, next.display, next.format, next.rate], [1280, 720, null, null, null]);
    await flush();
    assert.deepEqual([q.report().video.width, q.report().video.format], [1280, 'NV12']);
    // Nothing chosen: no chain, no time.
    await q.change({on: true});
    assert.equal(q.report().video.gpuMs, null);
  } finally { q.dom.window.close(); }
});

test("the Fit line's time names the size it was timed at where that is not the size drawn", async () => {
  // A 640×360 picture on a 4K screen: the gate times the chain at the screen's size and reads that for the picture.
  const p = processingPage({site: {on: true, deband: 'quality'}, screen: [3840, 2160, 1]});
  try {
    await flush();
    const v = p.report().video;
    assert.deepEqual([v.gpuMs, [...v.gpuAt]], [3.5, [3840, 2160]]);
  } finally { p.dom.window.close(); }
});

test('Compare original keeps the off reason when controls or protected video take over', async () => {
  const p = processingPage();
  try {
    await flush();
    const toggle = p.w.LuxAcrisProcessing.toggleCompare;
    toggle();
    p.video.controls = true;
    await p.frame(0.04);
    assert.equal(p.report().video.stages.deband, "Off · the browser's own video controls would be covered");
    toggle();
    assert.equal(p.report().video.compare, false);
    assert.deepEqual([...p.report().video.running], []);
    assert.equal(p.report().video.canCompare, false);
    assert.equal(p.canvas().style.visibility, 'hidden');
    toggle();
    assert.equal(p.report().video.compare, false, 'there is no processed picture to compare');
    p.video.controls = false;
    await p.frame(0.08);
    toggle();
    p.setMediaKeys({});
    await p.frame(0.12);
    assert.equal(p.report().video.status, 'Off · protected video');
    assert.equal(p.report().video.stages.deband, 'Off · protected video');
    toggle();
    assert.equal(p.canvas().style.visibility, 'hidden');
  } finally { p.dom.window.close(); }
});

test('Compare original follows the document across sources and replacement videos', async () => {
  const p = processingPage();
  try {
    await flush();
    p.w.LuxAcrisProcessing.toggleCompare();
    for (const event of ['emptied', 'loadstart', 'loadeddata']) {
      await p.event(event);
      assert.equal(p.report().video.compare, true, event);
      assert.equal(p.canvas().style.visibility, 'hidden', event);
    }
    const next = p.w.document.createElement('video');
    next.getBoundingClientRect = p.video.getBoundingClientRect;
    Object.defineProperties(next, {readyState: {value: 4}, videoWidth: {value: 1920}, videoHeight: {value: 1080}});
    p.video.replaceWith(next);
    next.dispatchEvent(new p.w.Event('loadedmetadata'));
    await flush();
    assert.equal(p.report().video.compare, true);
    assert.equal(p.canvas().style.visibility, 'hidden');
    p.w.LuxAcrisProcessing.toggleCompare();
    assert.equal(next.nextSibling.style.visibility, 'visible');
  } finally { p.dom.window.close(); }
});

test('Compare original ends on turning the site off or leaving the page', async () => {
  const p = processingPage();
  try {
    await flush();
    const toggle = p.w.LuxAcrisProcessing.toggleCompare;
    toggle();
    await p.change({on: false});
    assert.equal(p.report().video, null);
    await p.change({on: true, deband: 'quality'});
    assert.equal(p.report().video.compare, false);
    toggle();
    for (const type of ['pagehide', 'pageshow'])
      p.w.dispatchEvent(new p.w.PageTransitionEvent(type, {persisted: true}));
    await flush();
    assert.equal(p.report().video.compare, false);
    assert.equal(p.canvas().style.visibility, 'visible');
  } finally { p.dom.window.close(); }
});

test('Compare original keeps the view while the size, full-screen layout or GPU timings change', async () => {
  const p = processingPage({site: {on: true, deband: 'quality', double: 'on'}, double: true});
  try {
    await flush();
    p.w.LuxAcrisProcessing.toggleCompare();
    p.setSize([1280, 720]);
    await p.frame(0.04);
    assert.equal(p.report().video.width, 1280);
    assert.equal(p.report().video.compare, true);
    Object.defineProperty(p.w.document, 'fullscreenElement', {value: p.video.parentElement});
    p.state.rect = [1920, 1080];
    p.w.document.dispatchEvent(new p.w.Event('fullscreenchange'));
    await flush();
    assert.equal(p.report().video.stages.double, 'Held while Compare original is on');
    const before = p.counts.timed.length;
    await p.clearGates();
    assert.ok(p.counts.timed.length > before);
    assert.equal(p.report().video.compare, true);
    assert.equal(p.canvas().style.visibility, 'hidden');
  } finally { p.dom.window.close(); }
});

test('a page back from the back/forward cache uses the settings changed while it was away', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.ok(p.canvas() && p.report().on);
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide', {persisted: true}));
    // On another page the user turns this site off in the popup: the hidden page hears nothing.
    await p.change({on: false});
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow', {persisted: true}));
    await flush();
    assert.equal(p.report().on, false);
    assert.equal(p.report().video, null);
    // Turned on again while away: it is back on when shown.
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide', {persisted: true}));
    await p.change({on: true, deband: 'quality'});
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow', {persisted: true}));
    await flush();
    assert.equal(p.report().on, true);
    assert.ok(p.report().video);
  } finally { p.dom.window.close(); }
});

test('a page hidden again before its settings are read back stays stopped', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.ok(p.canvas() && p.report().video);
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide', {persisted: true}));
    await flush();
    assert.equal(p.canvas(), null);
    // Shown and hidden again at once: the read the show started finishes while the page is away.
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow', {persisted: true}));
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide', {persisted: true}));
    await flush();
    assert.equal(p.canvas(), null, 'nothing draws on a hidden page');
    assert.equal(p.report().video, null);
  } finally { p.dom.window.close(); }
});

test('processing reuses stored gate timings and measures again for another GPU', async () => {
  const first = processingPage();
  let gates;
  try { await flush(); gates = {...first.local.gates}; } finally { first.dom.window.close(); }
  const again = processingPage({gates});
  try {
    await flush();
    assert.equal(again.counts.timed.length, 0);
    assert.ok(again.canvas());
  } finally { again.dom.window.close(); }
  const moved = {};
  for (const [k, v] of Object.entries(gates)) moved[k.replace('test|', 'other|')] = v;
  const other = processingPage({gates: moved});
  try { await flush(); assert.equal(other.counts.timed.length, 1); } finally { other.dom.window.close(); }
});

test('a stored timing or failure is for the processing code that made it: other code times again', async () => {
  // The identity content.js holds (python -m luxacris.browser_shaders writes it), not the manifest's version: an
  // update that changes no processing script keeps the readings, and other scripts of one version read none.
  const build = /const scripts = '([0-9a-f]{16})'/.exec(read('processing/content.js'))[1];
  const runtime = version => ({sendMessage: async () => ({ok: false}), getManifest: () => ({version})});
  const first = processingPage({runtime: runtime('1.1.0')});
  let gates;
  try { await flush(); gates = {...first.local.gates}; } finally { first.dom.window.close(); }
  const [key] = Object.keys(gates);
  assert.ok(key.includes(`|${build}|1920x1080|deband:quality@`), key);
  assert.equal(Object.keys(gates).length, 1);
  const same = processingPage({runtime: runtime('1.1.1'), gates});
  try { await flush(); assert.equal(same.counts.timed.length, 0); } finally { same.dom.window.close(); }
  // The same code reads its record that Deband could not be made, or that its chain could not be: Deband stays
  // off, untimed.
  const failed = {[key.replace('@', '|failed@')]: {fail: 'gpu-memory', at: Date.now()}};
  const chainFailed = {[key + '|failed']: {fail: 'gpu-memory', at: Date.now()}};
  for (const kept of [failed, chainFailed]) {
    const off = processingPage({runtime: runtime('1.1.1'), gates: kept});
    try {
      await flush();
      assert.equal(off.counts.timed.length, 0);
      assert.equal(off.report().video.stages.deband, 'Off · not enough GPU memory');
    } finally { off.dom.window.close(); }
  }
  // Other processing code (of the same version too): none of the earlier code's readings is read.
  const other = 'f'.repeat(16);
  for (const kept of [gates, failed, chainFailed]) {
    const updated = processingPage({runtime: runtime('1.1.0'), gates: kept, scripts: other});
    try {
      await flush();
      assert.equal(updated.counts.timed.length, 1);
      assert.ok(updated.canvas());
      assert.ok(Object.keys(updated.local.gates).some(k => k.includes(`|${other}|1920x1080|deband:quality@`)));
    } finally { updated.dom.window.close(); }
  }
});

test('a chain with a scaler is timed at the size drawn: a reading at another size, larger or smaller, decides nothing', async () => {
  // A scaler's cost is not ordered by the size it draws: here the larger picture is the faster one (a 60 fps video,
  // 16.7 ms a frame).
  const cost = {2880: 15, 2560: 19};
  const run = async (rect, gates) => {
    const p = processingPage({site: {on: true, double: 'on'}, stages: ['upscale'], size: [1920, 1080], rect,
      screen: [2880, 1620, 1], gates});
    const time = p.w.LuxAcrisChain.time;
    p.w.LuxAcrisChain.time = async (device, chain, format, options) => {
      await time(device, chain, format, options);
      return cost[options.fullSize[0]];
    };
    try {
      await flush();
      for (let i = 0; i < 5; i++) await p.frame(i / 60);
      await flush();
      return {gates: {...p.local.gates}, timed: p.counts.timeOptions.map(o => o.fullSize.join('x')),
        running: [...p.report().video.running]};
    } finally { p.dom.window.close(); }
  };
  // In a 2560x1440 player on a 2880x1620 screen: timed at the size drawn only, too slow there.
  const smaller = await run([2560, 1440], {});
  assert.deepEqual(smaller.timed, ['2560x1440']);
  assert.deepEqual(smaller.running, []);
  // The screen's size: its own timing, which fits; the smaller picture's slow reading does not rule it out.
  const larger = await run([2880, 1620], smaller.gates);
  assert.deepEqual(larger.timed, ['2880x1620']);
  assert.deepEqual(larger.running, ['upscale']);
  // The larger picture's passing reading does not cover the smaller one: its own, slow reading decides.
  const again = await run([2560, 1440], larger.gates);
  assert.deepEqual(again.timed, []);
  assert.deepEqual(again.running, []);
  const only = await run([2560, 1440], Object.fromEntries(Object.entries(larger.gates).filter(([k]) => k.endsWith('x2880x1620'))));
  assert.deepEqual(only.timed, ['2560x1440']);
  assert.deepEqual(only.running, []);
});

for (const [name, options, reason] of [
  ['a protected video', {mediaKeys: {}}, 'Off · protected video'],
  ['a cross-origin video without CORS', {frameError: 'SecurityError'}, "Off · this site's video cannot be read"],
  ['an HDR video', {transfer: 'pq'}, 'Off · HDR video is not processed in the browser'],
  ['a video whose colours the browser does not report (Firefox)',
    {space: {primaries: null, transfer: null, matrix: null, fullRange: null}},
    'Off · the browser does not say whether this video is HDR'],
  ['a browser without WebGPU', {gpu: false}, 'Off · no WebGPU'],
  ['a browser whose canvas takes no format to draw on', {canvasFormats: []},
    'Off · this browser cannot show the processed picture'],
]) test(`processing stays off and draws nothing for ${name}`, async () => {
  const p = processingPage(options);
  try {
    await flush();
    await p.frame(0);
    const c = p.canvas();
    assert.ok(!c || c.style.visibility === 'hidden', 'nothing drawn over the video');
    assert.equal(p.counts.submits, 0);
    const r = p.report();
    assert.equal(r.video.status, reason);
    assert.equal(r.video.stages.deband, reason);
  } finally { p.dom.window.close(); }
});

test('the canvas is 16-bit float where the browser takes it, else the browser\'s own 8-bit format', async () => {
  const chrome = processingPage();
  try {
    await flush();
    assert.equal(chrome.report().canvas, 'rgba16float');
    assert.ok(chrome.counts.formats.length && chrome.counts.formats.every(f => f === 'rgba16float'));
  } finally { chrome.dom.window.close(); }
  // Firefox: its canvas has no rgba16float yet; the chain draws for, and the canvas takes, its preferred format.
  const firefox = processingPage({canvasFormats: ['bgra8unorm', 'rgba8unorm']});
  try {
    await flush();
    await firefox.frame(0);
    const r = firefox.report();
    assert.equal(r.canvas, 'bgra8unorm');
    assert.equal(r.video.status, null);
    assert.equal(r.video.stages.deband, 'On');
    assert.ok(firefox.counts.formats.length && firefox.counts.formats.every(f => f === 'bgra8unorm'));
    assert.ok(firefox.counts.configured.every(f => f === 'bgra8unorm'));
    assert.equal(firefox.canvas().style.visibility, 'visible');
    assert.ok(firefox.counts.submits > 0);
  } finally { firefox.dom.window.close(); }
});

test('an SDR video whose transfer Chromium does not name (bt470bg) is processed', async () => {
  const p = processingPage({space: {primaries: 'bt470bg', transfer: null, matrix: 'bt470bg', fullRange: false}});
  try {
    await flush();
    await p.frame(0);
    const r = p.report();
    assert.equal(r.video.status, null);
    assert.equal(r.video.stages.deband, 'On');
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.ok(p.counts.submits > 0);
  } finally { p.dom.window.close(); }
});

test('a video that becomes protected after it started is no longer drawn over', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.equal(p.canvas().style.visibility, 'visible');
    p.setMediaKeys({});
    await p.frame(0.04);
    assert.equal(p.canvas().style.visibility, 'hidden');
    assert.equal(p.report().video.status, 'Off · protected video');
  } finally { p.dom.window.close(); }
});

test('a stage too slow for the frame interval turns off with its measured time', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'},
    cost: {restore: 40, deband: 35, levels: 0}});
  try {
    await flush();
    assert.deepEqual([...p.report().video.running], ['restore', 'deband'], 'paused: the interval is unknown');
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    const r = p.report();
    assert.equal(r.video.stages.restore, 'Off · too slow on this GPU (41 ms per frame)');
    assert.equal(r.video.stages.deband, 'Off · too slow on this GPU (36 ms per frame)');
    assert.deepEqual([...r.video.running], []);
    assert.equal(p.canvas().style.visibility, 'hidden');
  } finally { p.dom.window.close(); }
});

test('Restore runs its luma net alone before it goes off, and its row says so', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'},
    cost: {restore: 30, 'restore-luma': 20, deband: 3}});
  const made = [];
  p.w.LuxAcrisRestore.create = async (...args) => { made.push([args[2], args[5]]); return {encode() {}, destroy() {}}; };
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    let r = p.report();
    assert.deepEqual([...r.video.running], ['restore-luma', 'deband']);
    assert.equal(r.video.stages.restore, 'On · luma only for this GPU');
    assert.equal(r.video.stages.deband, 'On');
    assert.deepEqual(made.at(-1), ['detail', 'luma'], 'the chain that runs makes Restore luma only, at its preset');
    assert.ok(Object.keys(p.local.gates).some(k => k.endsWith('|restore-luma:detail+deband:quality@640x360')));
    // At twice the speed the luma net does not fit either: Restore is off, Deband runs.
    p.video.playbackRate = 2;
    await p.event('ratechange');
    for (let i = 0; i < 14; i++) await p.frame(1 + i / 30);
    await flush();
    r = p.report();
    assert.deepEqual([...r.video.running], ['deband']);
    assert.equal(r.video.stages.restore, 'Off · too slow on this GPU (24 ms per frame)');
  } finally { p.dom.window.close(); }
});

// processing/restore.js is generated (luxacris/web_restore.py): the player's passes translated, or, when a
// pass cannot be translated, no passes and the reason (UNTRANSLATED), so Restore stays off and says so.
function restoreScript(text = read('processing/restore.js'), globals = {}) {
  const context = vm.createContext(globals);
  vm.runInContext(text, context);
  return context.LuxAcrisRestore;
}

test('Restore refuses an unknown preset before it prepares any GPU work', async () => {
  const R = restoreScript();
  for (const preset of ['auto', 'toString'])
    await assert.rejects(R.create({}, [], preset, 8), {reason: 'unsupported'});
});

// The planes the chain unpacks a w x h picture into (processing/chain.js), as the page gives them to a stage.
function chainPlanes(w, h) {
  const context = vm.createContext({});
  vm.runInContext(read('processing/chain.js'), context);
  return context.LuxAcrisChain.stagePlanes(w, h);
}
const GPU_GLOBALS = {GPUShaderStage: {COMPUTE: 4}, GPUBufferUsage: {STORAGE: 128, UNIFORM: 64, COPY_DST: 8}};

test('the browser Restore is off for its size only beyond what the device holds, and a failed translation keeps it off with its reason', async () => {
  const R = restoreScript();
  // WebGPU's smallest limits (no device given) hold 1440p and 4K either way round.
  for (const [width, height] of [[1920, 1080], [2560, 1440], [3840, 2160], [2160, 3840]])
    assert.equal(R.available(null, {planes: chainPlanes(width, height)}), null, `${width}x${height}`);
  assert.equal(R.available(null, {planes: chainPlanes(7680, 4320)}), 'too-large');
  // The check weighs what create() makes on the same planes: a device whose limit is exactly that runs
  // Restore, one byte less keeps it off. Odd sides, whose half planes round up.
  const made = [];
  const device = {createBindGroupLayout: d => d, createPipelineLayout: d => d, createShaderModule: d => d,
    createComputePipelineAsync: async d => d, createBuffer: d => { made.push(d); return {...d, destroy() {}}; },
    queue: {writeBuffer() {}}};
  const w = 5793, h = 3259, planes = chainPlanes(w, h);
  (await restoreScript(undefined, GPU_GLOBALS).create(device, planes, 'detail', 8)).destroy();
  const maps = made.filter(b => b.usage === 128).map(b => b.size);
  // Each map holds the larger net's cells times its channels in 16-bit floats (the nets as generated).
  const nets = JSON.parse(/const NETS = (\{.*?\}),/.exec(read('processing/restore.js'))[1]);
  const bytesOf = n => Math.max(...planes.map(p => {
    const [r, c] = n[p.components === 1 ? 'Y' : 'C'];
    return Math.ceil(p.width / r) * Math.ceil(p.height / r) * c * 2;
  }));
  const bytes = bytesOf(nets);
  assert.deepEqual(maps, [bytes, bytes]);
  // Each plane is weighed by its own net: a chroma net wider than the luma one sizes the maps.
  const wide = read('processing/restore.js').replace('"C": [2, 16]', '"C": [2, 128]');
  assert.notEqual(wide, read('processing/restore.js'));
  made.length = 0;
  (await restoreScript(wide, GPU_GLOBALS).create(device, planes, 'detail', 8)).destroy();
  const wideBytes = bytesOf({...nets, C: [2, 128]});
  assert.ok(wideBytes > bytes);
  assert.deepEqual(made.filter(b => b.usage === 128).map(b => b.size), [wideBytes, wideBytes]);
  const gpu = limit => ({device: {limits: {maxStorageBufferBindingSize: limit}}});
  assert.equal(R.available(gpu(maps[0]), {planes}), null);
  assert.equal(R.available(gpu(maps[0] - 1), {planes}), 'too-large');
  assert.equal(processingLogic().verdictText({state: 'off', reason: 'too-large'}),
    'Off · this video is too large for Restore on this GPU');
  assert.deepEqual([...R.presets], ['detail', 'compressed']);
  const text = read('processing/restore.js');
  assert.match(text, /UNTRANSLATED = null;/);
  const off = restoreScript(text.replace(/const PASSES = \[.*?\];\n/s, 'const PASSES = [];\n')
    .replace('UNTRANSLATED = null;', 'UNTRANSLATED = "Restore Y L1: a call to foo()";'));
  assert.equal(off.available(null, {planes: chainPlanes(640, 360)}), 'not-translated');
  const L = processingLogic();
  assert.equal(L.verdictText({state: 'off', reason: 'not-translated'}),
    'Off · not available in the browser in this version');
  // On a page: Restore is off with that reason, Deband still runs.
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'}});
  p.w.LuxAcrisRestore.available = () => 'not-translated';
  try {
    await flush();
    const r = p.report();
    assert.equal(r.video.stages.restore, 'Off · not available in the browser in this version');
    assert.equal(r.video.stages.deband, 'On');
    assert.deepEqual([...r.video.running], ['deband']);
  } finally { p.dom.window.close(); }
});

test('Restore binds each plane in its place and runs each pass over its own plane at the video\'s size', async () => {
  const log = [];
  let n = 0, pipe = null;
  const device = {createBindGroupLayout: d => d, createPipelineLayout: d => d, createShaderModule: d => d,
    createComputePipelineAsync: async d => ({name: d.compute.module.label}),
    createBuffer: d => ({...d, label: `b${n++}`, destroy() {}}), createBindGroup: d => d,
    queue: {writeBuffer: (b, o, data) => log.push(['uniform', [...new Int32Array(data, 0, 4)], [...new Float32Array(data, 16, 2)]])}};
  // A 4K picture with odd sides, at 10 bits, compressed: its planes 3841x2161 and 1921x1081.
  const stage = await restoreScript(undefined, GPU_GLOBALS).create(device, chainPlanes(3841, 2161), 'compressed', 10);
  stage.encode({setBindGroup: (i, g) => log.push(['bind', Array.from(g.entries, e => e.resource.buffer.label)]),
    setPipeline: p => { pipe = p; }, dispatchWorkgroups: (...a) => log.push([pipe.name, a])},
  [{label: 'y0'}, {label: 'c0'}], [{label: 'y1'}, {label: 'c1'}]);
  stage.destroy();
  // The uniform buffer (made third, after the two feature maps), the maps, then each plane's input and output.
  const passes = JSON.parse(/const PASSES = (\[.*?\]);\r?\n/s.exec(read('processing/restore.js'))[1]);
  assert.ok(passes.some(([, plane]) => plane === 'C'));
  assert.deepEqual(log, [['uniform', [3841, 2161, 1921, 1081], [4, 3]], ['bind', ['b2', 'b0', 'b1', 'y0', 'c0', 'y1', 'c1']],
    ...passes.map(([name, plane]) => [name, plane === 'Y' ? [241, 136] : [121, 68]])]);
});

test('Restore luma only runs the luma net alone and says so to the chain', async () => {
  const log = [];
  let pipe = null;
  const device = {createBindGroupLayout: d => d, createPipelineLayout: d => d, createShaderModule: d => d,
    createComputePipelineAsync: async d => ({name: d.compute.module.label}),
    createBuffer: d => ({...d, destroy() {}}), createBindGroup: d => d, queue: {writeBuffer() {}}};
  const passes = JSON.parse(/const PASSES = (\[.*?\]);\r?\n/s.exec(read('processing/restore.js'))[1]);
  for (const form of [null, 'luma']) {
    const stage = await restoreScript(undefined, GPU_GLOBALS).create(device, chainPlanes(640, 360), 'detail', 8, null, form);
    log.length = 0;
    stage.encode({setBindGroup() {}, setPipeline: p => { pipe = p; }, dispatchWorkgroups: () => log.push(pipe.name)},
      [{label: 'y0'}, {label: 'c0'}], [{label: 'y1'}, {label: 'c1'}]);
    assert.equal(stage.lumaOnly, form === 'luma');
    assert.deepEqual(log, passes.filter(([, plane]) => form !== 'luma' || plane === 'Y').map(([name]) => name));
  }
  assert.ok(passes.some(([, plane]) => plane === 'C'));
});

test('Restore on Auto runs as the players answer the usual web stream of the video\'s size; Detail by hand runs at 4K', async () => {
  const auto = 'Auto · off · web video of this size is usually a high quality source';
  for (const [size, restore, state] of [[[1920, 1080], 'auto', 'On'], [[1080, 1920], 'auto', 'On'],
    [[2560, 1080], 'auto', 'On'], [[2560, 1440], 'auto', auto], [[3840, 2160], 'auto', auto],
    [[3840, 2160], 'detail', 'On']]) {
    const p = processingPage({site: {on: true, restore, deband: 'quality'}, size});
    const presets = [];
    p.w.LuxAcrisRestore.create = async (device, planes, preset) => { presets.push(preset); return {encode() {}, destroy() {}}; };
    try {
      await flush();
      const r = p.report();
      assert.equal(r.video.stages.restore, state, `${size} ${restore}`);
      const runs = state === 'On';
      assert.deepEqual([...new Set(presets)], runs ? ['detail'] : []);
      assert.deepEqual([...r.video.running], runs ? ['restore', 'deband'] : ['deband']);
      // Left off by Auto, Restore is never timed; where it runs, it is timed at the preset it draws with.
      assert.equal(p.counts.timed.some(n => n.includes('restore')), runs);
      assert.equal(Object.keys(p.local.gates).some(k => k.includes(`|${size.join('x')}|restore:detail+deband:quality@`)), runs);
    } finally { p.dom.window.close(); }
  }
});

test('the Auto choice in the popup says what Auto picks for the video shown', async () => {
  for (const [size, label] of [[[1920, 1080], 'Auto · Restore detail'], [[3840, 2160], 'Auto · off'], [null, 'Auto · Restore detail']]) {
    const live = processingPage({site: {on: true, restore: 'auto', deband: 'quality'}, size: size || [1920, 1080]});
    const site = live.origin;
    try {
      await flush();
      const doc = tabDocument('video', site);
      if (size) doc.LuxAcrisProcessing = live.w.LuxAcrisProcessing;
      const p = processingPopup({tabUrl: site, sites: {[site]: {on: true, restore: 'auto', deband: 'quality'}},
        granted: [site + '/*'], frames: [doc]});
      try {
        await flush();
        const option = [...p.$('restore').options].find(o => o.value === 'auto');
        assert.equal(option.textContent, label, String(size));
        assert.equal(p.$('restore').value, 'auto');
        assert.equal([...p.$('deband').options].find(o => o.value === 'auto').textContent, 'Auto · Deband compressed');
      } finally { p.dom.window.close(); }
    } finally { live.dom.window.close(); }
  }
});

test('a choice that runs the same on the playing video keeps its picture; one that changes it builds again', async () => {
  // At 1080p Auto runs Restore detail: Auto and Detail are the same chain. Compressed is another.
  for (const [from, to, again] of [['auto', 'detail', false], ['detail', 'auto', false], ['detail', 'compressed', true]]) {
    const p = processingPage({site: {on: true, restore: from}, stages: ['restore']});
    try {
      await flush();
      await p.frame(0);
      const canvas = p.canvas(), hidden = [];
      assert.equal(canvas.style.visibility, 'visible');
      const watch = new p.w.MutationObserver(records => hidden.push(...records.map(r => r.oldValue)
        .filter(old => /visibility: hidden/.test(old || ''))));
      watch.observe(canvas, {attributes: true, attributeFilter: ['style'], attributeOldValue: true});
      const made = p.counts.created.length;
      await p.change({on: true, restore: to});
      await p.frame(1 / 30);
      await flush();
      watch.disconnect();
      assert.equal(hidden.length > 0, again, `${from} to ${to}`);
      assert.equal(p.counts.created.length > made, again, `${from} to ${to}`);
      assert.equal(p.canvas().style.visibility, 'visible');
      assert.deepEqual([...p.report().video.running], ['restore']);
    } finally { p.dom.window.close(); }
  }
  // At 4K, where Auto leaves Restore off, Detail changes what runs.
  const p = processingPage({site: {on: true, restore: 'auto'}, stages: ['restore'], size: [3840, 2160]});
  try {
    await flush();
    assert.deepEqual([...p.report().video.running], []);
    await p.change({on: true, restore: 'detail'});
    assert.deepEqual([...p.report().video.running], ['restore']);
  } finally { p.dom.window.close(); }
});

test('Restore on Auto starts when a 4K rendition gives way to 1080p, with no chain running before', async () => {
  const p = processingPage({site: {on: true, restore: 'auto'}, stages: ['restore'], size: [3840, 2160]});
  try {
    await flush();
    assert.equal(p.report().video.stages.restore, 'Auto · off · web video of this size is usually a high quality source');
    assert.deepEqual([...p.report().video.running], []);
    p.setSize([1920, 1080]);
    await p.frame(0);
    await flush();
    await p.frame(1 / 30);
    assert.equal(p.report().video.stages.restore, 'On');
    assert.deepEqual([...p.report().video.running], ['restore']);
  } finally { p.dom.window.close(); }
});

test('Restore\'s size reason reaches the row, read against the device the page opened', async () => {
  // A device whose limit lies between WebGPU's smallest and what an 8K picture needs: 6K runs, 8K does not.
  for (const [size, state] of [[[6144, 3456], 'On'], [[7680, 4320], 'Off · this video is too large for Restore on this GPU']]) {
    const p = processingPage({site: {on: true, restore: 'detail'}, stages: ['restore'], size, bindingMost: 200e6});
    try {
      await flush();
      assert.equal(p.report().video.stages.restore, state, String(size));
    } finally { p.dom.window.close(); }
  }
});

test('Denoise runs first of the plane stages, and says why it is off below 16x16', async () => {
  let p = processingPage({site: {on: true, restore: 'detail', denoise: 'strong'}, stages: ['denoise', 'restore']});
  try {
    await flush();
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['denoise+restore']);
    assert.ok(Object.keys(p.local.gates).some(k => k.endsWith('|1920x1080|denoise:strong+restore:detail@640x360')));
    const r = p.report();
    assert.equal(r.video.stages.denoise, 'On');
    assert.deepEqual([...r.video.running], ['denoise', 'restore']);
  } finally { p.dom.window.close(); }
  p = processingPage({site: {on: true, restore: 'detail', denoise: 'strong'}, stages: ['denoise', 'restore'], size: [8, 360]});
  try {
    await flush();
    const r = p.report();
    assert.equal(r.video.stages.denoise, 'Off · picture too small');
    assert.deepEqual([...r.video.running], ['restore']);
  } finally { p.dom.window.close(); }
});

test('a stage the GPU cannot make is off with the GPU\'s reason, and kept as the GPU\'s failure', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', denoise: 'strong'}, stages: ['denoise', 'restore']});
  // As the browser rejects a pipeline it cannot make (more workgroup memory than the device allows): a
  // GPUPipelineError, a DOMException with a reason of its own.
  p.w.LuxAcrisDenoise.create = async () => {
    throw Object.assign(new p.w.DOMException('The total use of workgroup storage is larger than the maximum allowed.',
      'GPUPipelineError'), {reason: 'validation'});
  };
  try {
    await flush();
    const r = p.report();
    assert.equal(r.video.stages.denoise, 'Off · the GPU could not run it');
    assert.deepEqual([...r.video.running], ['restore']);
    const stored = Object.entries(p.local.gates).filter(([k]) => k.includes('|denoise:strong|failed@')).map(([, e]) => e.fail);
    assert.deepEqual(stored, ['gpu-error']);
  } finally { p.dom.window.close(); }
});

test('Denoise gets the planes of an odd picture, and is made again for a new size on the same video', async () => {
  const p = processingPage({site: {on: true, denoise: 'medium'}, stages: ['denoise'], size: [641, 361]});
  const made = [];
  p.w.LuxAcrisDenoise.create = async (device, planes) => {
    made.push(planes.map(q => `${q.width}x${q.height}`).join(' '));
    return {encode() {}, destroy() {}};
  };
  try {
    await flush();
    for (let i = 0; i < 3; i++) await p.frame(i / 25);
    p.setSize([1280, 720]);
    await p.frame(3 / 25);
    await flush();
    assert.deepEqual(made.filter((m, i) => made.indexOf(m) === i), ['641x361 321x181', '1280x720 640x360']);
    assert.ok(Object.keys(p.local.gates).some(k => k.endsWith('|1280x720|denoise:medium@640x360')));
    assert.deepEqual([...p.report().video.running], ['denoise']);
    assert.equal(p.report().video.width, 1280);
  } finally { p.dom.window.close(); }
});

test('a stage whose script cannot be loaded stays off with its reason; other stages still run', async () => {
  const p = processingPage({site: {on: true, deband: 'compressed', double: 'on'}});
  try {
    await flush();
    const r = p.report();
    assert.equal(r.video.stages.double, 'On · Bilinear (Downscale off · could not be loaded; reload the page to try again)');
    assert.equal(r.video.stages.deband, 'On');
    assert.deepEqual([...r.video.running], ['deband']);
  } finally { p.dom.window.close(); }
});

test('a stage script is asked for only when the site uses it, into the frame that asked', async () => {
  const asked = [];
  let page;
  const runtime = {id: 'ext', sendMessage: async message => {
    if (message.type === 'processing-stage') asked.push(message);
    if (message.stage === 'double') page.w.LuxAcrisDouble = {activate: 1.6, create: async () => ({doubles: true, encode() {}, destroy() {}}),
      available: () => null};
    return {ok: true};
  }};
  page = processingPage({site: {on: true, deband: 'quality', double: 'on'}, runtime, rect: [3840, 2160]});
  try {
    await flush();
    assert.deepEqual(asked.map(m => [m.type, m.stage]), [['processing-stage', 'double'], ['processing-stage', 'upscale'], ['processing-stage', 'downscale']], 'Deband was there already');
    assert.equal(page.report().video.stages.double, 'On · Double');
  } finally { page.dom.window.close(); }
});

test("Sharpen draws the visible canvas within its measured screen size", async () => {
  const p = processingPage({site: {on: true, deband: 'quality', sharpen: 'medium'}, stages: ['deband', 'sharpen'],
    screen: [2560, 1440, 1.5]});
  try {
    await flush();
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['deband+sharpen']);
    assert.deepEqual(p.counts.timeOptions.map(o => o.size && [...o.size]), [[3840, 2160]]);
    const keys = Object.keys(p.local.gates);
    assert.ok(keys.some(k => k.endsWith('deband:quality+sharpen:medium@3840x2160')), keys.join());
    const r = p.report();
    assert.deepEqual([...r.video.running], ['deband', 'sharpen']);
    assert.equal(r.video.stages.sharpen, 'On');
    await p.frame(0.04);
    // The canvas is 640 x 360 CSS pixels at 1.5 device pixels each.
    assert.deepEqual([...p.counts.views.at(-1).size], [960, 540]);
  } finally { p.dom.window.close(); }
  // On another screen the timing is another one; sharpen.js is asked for when the site uses it.
  const asked = [];
  let q;
  const runtime = {id: 'ext', sendMessage: async message => {
    if (message.type === 'processing-stage') asked.push(message.stage);
    if (message.stage === 'sharpen') q.w.LuxAcrisSharpen = {create: async () => ({shown: true, encode() {}, destroy() {}}),
      available: () => null};
    return {ok: true};
  }};
  q = processingPage({site: {on: true, sharpen: 'low'}, stages: [], screen: [1920, 1080, 1], runtime});
  try {
    await flush();
    assert.deepEqual(asked, ['sharpen']);
    assert.deepEqual(Object.keys(q.local.gates).map(k => k.split('|').at(-1)), ['sharpen:low@1920x1080']);
    assert.equal(q.report().video.stages.sharpen, 'On');
  } finally { q.dom.window.close(); }
});

test('output stages follow the visible size and reuse its measured timing', async () => {
  // Too slow at a zoomed size, so nothing runs: zoomed back, it is timed again and runs.
  const z = processingPage({site: {on: true, sharpen: 'low'}, stages: ['sharpen'], screen: [1280, 720, 1],
    rect: [1600, 900], slowAbove: 1500});
  try {
    await flush();
    for (let i = 1; i <= 13; i++) await z.frame(i / 24);
    assert.match(z.report().video.stages.sharpen, /^Off · too slow on this GPU/);
    z.state.rect = [640, 360];
    await z.frame(14 / 24);
    await flush();
    assert.deepEqual(z.counts.timeOptions.map(o => [...o.size]), [[1600, 900], [1280, 720]]);
    assert.equal(z.report().video.stages.sharpen, 'On');
  } finally { z.dom.window.close(); }
  // A picture cropped to its element (object-fit: cover) is timed at the part shown, not the whole.
  const c = processingPage({site: {on: true, sharpen: 'low'}, stages: ['sharpen'], screen: [720, 1280, 1],
    rect: [720, 1280]});
  try {
    c.video.style.objectFit = 'cover';
    await c.event('loadeddata');
    await flush();
    assert.deepEqual(c.counts.timeOptions.map(o => [...o.size]).at(-1), [720, 1280]);
    await c.frame(0.04);
    assert.deepEqual([...c.counts.views.at(-1).size], [720, 1280]);
  } finally { c.dom.window.close(); }
  const f = processingPage({site: {on: true, sharpen: 'low'}, stages: ['sharpen'], screen: [1280, 720, 1],
    rect: [1600, 900, 0.5, 0]});
  try {
    await flush();
    assert.deepEqual(f.counts.timeOptions.map(o => [...o.size]), [[1600, 900]]);
    await f.frame(0.04);
    assert.deepEqual([...f.counts.views.at(-1).size], [1600, 900]);
    await f.frame(0.08);
    assert.equal(f.counts.timed.length, 1);
    f.state.rect = [1280, 720, 0.5, 0];
    await f.frame(0.12);
    await flush();
    assert.deepEqual(f.counts.timeOptions.map(o => [...o.size]), [[1600, 900]]);
    await f.frame(0.16);
    assert.deepEqual([...f.counts.views.at(-1).size], [1280, 720]);
    assert.equal(f.counts.timed.length, 1);
  } finally { f.dom.window.close(); }
});

test('non-square pixels and a video shown alone in full screen are not drawn over', async () => {
  const p = processingPage({square: false});
  try {
    await flush();
    assert.equal(p.report().video.stages.deband, "Off · this video's pixels are not square");
    assert.equal(p.counts.timed.length, 0);
  } finally { p.dom.window.close(); }
  const q = processingPage();
  try {
    await flush();
    Object.defineProperty(q.w.document, 'fullscreenElement', {get: () => q.video, configurable: true});
    await q.frame(0.04);
    assert.equal(q.canvas().style.visibility, 'hidden');
    assert.equal(q.report().video.status, 'Off · the site shows the video alone in full screen');
  } finally { q.dom.window.close(); }
});

test('nothing is drawn over the browser\'s own controls, a turned video or picture-in-picture', async () => {
  for (const [name, setup, text] of [
    ['controls', p => { p.video.controls = true; }, "Off · the browser's own video controls would be covered"],
    ['mirrored', p => { p.video.style.transform = 'scaleX(-1)'; }, 'Off · the site turns, skews or mirrors the video'],
    ['picture-in-picture', p => Object.defineProperty(p.w.document, 'pictureInPictureElement',
      {get: () => p.video, configurable: true}), 'Off · the video plays in picture-in-picture'],
  ]) {
    const p = processingPage();
    try {
      await flush();
      assert.equal(p.canvas().style.visibility, 'visible', name);
      setup(p);
      const before = p.counts.submits;
      await p.frame(0.04);
      assert.equal(p.canvas().style.visibility, 'hidden', name);
      assert.equal(p.counts.submits, before, `${name}: nothing drawn`);
      assert.equal(p.report().video.status, text);
    } finally { p.dom.window.close(); }
  }
});

// A WebVTT cue on the page, as Chrome gives it: VTTCue's settings and its markup from `parts` (a text, [tag, text,
// class] an element, ['@', time] a timestamp).
function pageCue(w, parts, settings = {}, gives = undefined) {
  return vttCue({...settings, getCueAsHTML() {
    const f = w.document.createDocumentFragment();
    for (const part of [].concat(parts)) {
      if (typeof part === 'string') f.append(part);
      else if (part[0] === '@') f.append(w.document.createProcessingInstruction('timestamp', part[1]));
      else {
        const e = w.document.createElement(part[0]);
        e.textContent = part[1];
        if (part[2]) e.className = part[2];
        f.append(e);
      }
    }
    return f;
  }}, gives);
}
// A text track: its cues, the active ones, its kind and mode; `cuechange()`: the browser's active cues changed.
function textTrack(cues, active = cues, kind = 'subtitles', mode = 'showing') {
  const heard = new Set();
  return {kind, mode, cues, activeCues: active, addEventListener: (type, fn) => { if (type === 'cuechange') heard.add(fn); },
    removeEventListener: (type, fn) => heard.delete(fn), cuechange: async () => { for (const fn of heard) fn(); await flush(); }};
}
const captionBoxes = p => Array.from(p.captions()?.firstChild.children || []);

test('the browser\'s subtitles show over the processed picture, which stays on, as its cues come and go', async () => {
  const p = processingPage();
  try {
    await flush();
    const first = pageCue(p.w, ['Bottom ', ['b', 'line']]), top = pageCue(p.w, 'Top', {line: 0, align: 'start', position: 10, size: 40});
    const track = textTrack([first, top], [first]);
    p.setTracks([textTrack([], [], 'metadata'), track]);
    await p.trackChange();
    assert.equal(p.canvas().nextSibling?.className, 'luxacris-captions', 'over the canvas from the cue change on');
    await p.frame(0.04);
    const host = p.canvas().nextSibling;
    assert.equal(host.className, 'luxacris-captions');
    assert.equal(host.style.pointerEvents, 'none');
    // The page sees the host, not the cues or their style: its root closed, hidden from assistive technology.
    assert.equal(host.shadowRoot, null);
    assert.equal(host.getAttribute('aria-hidden'), 'true');
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(host.style.visibility, 'visible');
    assert.equal(p.report().video.status, null);
    assert.equal(p.report().video.stages.deband, 'On');
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['Bottom line']);
    const [box] = captionBoxes(p), text = box.firstChild;
    assert.equal(text.querySelector('b').textContent, 'line');
    // The browser's: 5 % of the box's smaller side; Windows' caption style as the browser connection read it (the
    // default theme here); the cue's own box.
    assert.equal(p.captions().firstChild.style.fontSize, '18px');
    assert.equal(text.style.fontFamily, 'Tahoma');
    assert.equal(text.style.backgroundColor, 'rgba(0, 0, 0, 0.749)');
    assert.equal(text.style.color, 'rgb(255, 255, 255)');
    assert.deepEqual([box.style.left, box.style.width, box.style.textAlign, box.style.whiteSpace, box.style.direction],
      ['0%', '100%', 'center', 'pre-wrap', 'ltr']);
    // A box taller than wide: 5 % of its width.
    p.state.rect = [300, 600];
    await p.frame(0.06);
    assert.equal(p.captions().firstChild.style.fontSize, '15px');
    p.state.rect = [640, 360];
    // A cue that comes is added, and one that ends goes, at the track's cue change with no frame to come.
    track.activeCues = [first, top];
    await track.cuechange();
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['Bottom line', 'Top']);
    track.activeCues = [top];
    await track.cuechange();
    assert.deepEqual(captionBoxes(p).map(b => [b.textContent, b.style.left, b.style.width, b.style.textAlign]),
      [['Top', '10%', '40%', 'start']]);
    assert.equal(host.style.visibility, 'visible');
    // Compare original shows the browser's own: the layer goes with the canvas, and comes back with it.
    p.w.LuxAcrisProcessing.toggleCompare();
    assert.equal(host.style.visibility, 'hidden');
    p.w.LuxAcrisProcessing.toggleCompare();
    await p.frame(0.16);
    assert.equal(host.style.visibility, 'visible');
    // A picture the canvas must leave takes the layer with it; the layer still follows the cues meanwhile.
    Object.defineProperty(p.w.document, 'pictureInPictureElement', {get: () => p.video, configurable: true});
    await p.frame(0.2);
    assert.equal(host.style.visibility, 'hidden');
    track.activeCues = [first, top];
    await track.cuechange();
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['Top', 'Bottom line']);
    assert.equal(host.style.visibility, 'hidden');
    Object.defineProperty(p.w.document, 'pictureInPictureElement', {get: () => null, configurable: true});
    await p.frame(0.24);
    assert.equal(host.style.visibility, 'visible');
    // Turned off on the site, they go at once, also with no frame to come, and the picture stays processed; turned on,
    // they come back.
    track.mode = 'hidden';
    await p.trackChange();
    assert.deepEqual(captionBoxes(p), []);
    assert.equal(p.canvas().style.visibility, 'visible');
    track.mode = 'showing';
    await p.trackChange();
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['Bottom line', 'Top'], 'laid out afresh, in the browser order');
    // With no cue the layer is hidden and no longer placed.
    track.activeCues = [];
    await track.cuechange();
    assert.equal(host.style.visibility, 'hidden');
    let placed = 0;
    host.getBoundingClientRect = () => { placed++; return {left: 0, top: 0, width: 0, height: 0}; };
    for (const t of [0.28, 0.32]) await p.frame(t);
    assert.equal(placed, 0);
    // Processing turned off takes the layer away.
    await p.change({on: false});
    assert.equal(host.isConnected, false);
  } finally { p.dom.window.close(); }
});

// A runtime whose caption style answers the test gives (`answers`, in the order asked).
function captionAsks() {
  const answers = [];
  return {answers, runtime: {sendMessage: message => new Promise(resolve => {
    if (message.type === 'processing-captions') answers.push(resolve); else resolve({ok: false});
  })}};
}

test('Windows\' caption style is asked when processing starts, so the first subtitles do not wait for it', async () => {
  const {answers, runtime} = captionAsks();
  const p = processingPage({runtime});
  try {
    await flush();
    assert.equal(answers.length, 1, 'asked ahead, with no subtitles yet');
    answers[0]({ok: true, values: WINDOWS_THEME});
    await flush();
    p.setTracks([textTrack([pageCue(p.w, 'text')])]);
    await p.trackChange();
    assert.equal(p.report().video.status, null, 'the first subtitles find the reading there');
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(answers.length, 1, 'turning subtitles on asks nothing');
  } finally { p.dom.window.close(); }
});

test('a missed caption style is asked again on the scan while subtitles show; an earlier ask\'s late answer counts no longer',
  async () => {
  const {answers, runtime} = captionAsks();
  const p = processingPage({runtime});
  try {
    await flush();
    p.setTracks([textTrack([pageCue(p.w, 'text')])]);
    await p.trackChange();
    answers[0]({ok: false});
    await flush();
    await p.frame(0.04);
    assert.equal(p.report().video.status, "Off · the browser's subtitles would be covered");
    await new Promise(resolve => setTimeout(resolve, 2100));    // two scans
    assert.equal(answers.length, 3, 'asked again on each scan while subtitles show');
    answers[2]({ok: true, values: WINDOWS_THEME});
    await flush();
    answers[1]({ok: false});
    await flush();
    await p.frame(0.08);
    assert.equal(p.report().video.status, null, 'on again with no subtitles turned off and on; the late answer counts no longer');
  } finally { p.dom.window.close(); }
});

test('a cue the page edits while it shows is laid out again after those shown, as the browser does; one unchanged keeps its box',
  async () => {
  const p = processingPage();
  try {
    await flush();
    const cues = ['first', 'second', 'third'].map(text => pageCue(p.w, text, {text}));
    p.setTracks([textTrack(cues)]);
    await p.trackChange();
    await p.frame(0.04);
    const kept = captionBoxes(p)[1];
    // Its words: made again with them and laid out after the others (the browser shows the edit at once, with no
    // event; the layer at its next frame).
    cues[0].getCueAsHTML = () => { const f = p.w.document.createDocumentFragment(); f.append('corrected'); return f; };
    cues[0].text = 'corrected';
    await p.frame(0.08);
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['second', 'third', 'corrected']);
    assert.equal(captionBoxes(p)[0], kept, 'the unchanged cue keeps its box');
    // Each setting that places it, or makes the browser lay it out again: the cue goes after the others.
    let t = 0.08;
    for (const [setting, value] of [['line', 0], ['snapToLines', false], ['position', 30], ['size', 50], ['align', 'start'],
      ['vertical', 'rl'], ['startTime', 0.01], ['endTime', 9], ['id', 'x'], ['pauseOnExit', true]]) {
      const cue = cues.find(c => c.text === captionBoxes(p)[0].textContent);
      cue[setting] = value;
      await p.frame(t += 0.04);
      assert.equal(captionBoxes(p).at(-1).textContent, cue.text, setting);
    }
  } finally { p.dom.window.close(); }
});

test('the layer follows the track list: a cue whose tracks ahead change keeps its box; a removed track\'s cues go at once',
  async () => {
  const p = processingPage();
  try {
    await flush();
    const one = textTrack([pageCue(p.w, 'one', {text: 'one'})]), two = textTrack([pageCue(p.w, 'two', {text: 'two'})]);
    p.setTracks([one, two]);
    await p.trackChange();
    await p.frame(0.04);
    const kept = captionBoxes(p).find(b => b.textContent === 'two');
    // The first track hidden: the browser keeps the second's cue where it was, its line taken from the tracks ahead.
    one.mode = 'hidden';
    await p.trackChange();
    assert.equal(captionBoxes(p).length, 1);
    assert.equal(captionBoxes(p)[0], kept, 'the same box, where it was');
    // A track taken out of the list (removetrack): its cues go with no frame to come.
    p.setTracks([one]);
    await p.trackChange('removetrack');
    assert.deepEqual(captionBoxes(p), []);
  } finally { p.dom.window.close(); }
});

test('the page\'s rules are read once for each sheet as it is: cue changes and frames read none again; a rule written into a sheet counts at the next frame',
  async () => {
  const p = processingPage();
  try {
    await flush();
    let reads = 0;
    const counted = selector => ({get selectorText() { reads++; return selector; }});
    const nested = [counted('.other ::cue')], rules = [counted('video'), {selectorText: '#box', cssRules: nested}];
    Object.defineProperty(p.w.document, 'adoptedStyleSheets', {value: [{media: {mediaText: ''}, cssRules: rules}], configurable: true});
    const track = textTrack([pageCue(p.w, 'a')]);
    p.setTracks([track]);
    await p.trackChange();
    await p.frame(0.04);
    const once = reads;
    assert.ok(once > 0);
    for (let i = 0; i < 3; i++) {
      await track.cuechange();
      await p.frame(0.08 + i * 0.04);
    }
    assert.equal(reads, once, 'nothing read again while the sheet is as it was');
    assert.equal(p.report().video.status, null);
    // The page's insertRule, into a nested rule and into the sheet: each counts at the next frame.
    nested.push({selectorText: 'video::cue'});
    await p.frame(0.24);
    assert.equal(p.report().video.status, "Off · the site's subtitle style cannot be matched", 'nested, at the next frame');
    nested.pop();
    await p.frame(0.28);
    assert.equal(p.report().video.status, null);
    rules.push({selectorText: '#box video::cue'});
    await p.frame(0.32);
    assert.equal(p.report().video.status, "Off · the site's subtitle style cannot be matched", 'at the next frame');
  } finally { p.dom.window.close(); }
});

test('cues that come together are laid out in the browser\'s order: the earlier start first, across tracks too', async () => {
  const p = processingPage();
  try {
    await flush();
    // Measured in Chrome 159 and Edge 158: one track's cues as the track orders them (the latest end first), and the
    // page's own track's cue that starts earlier before the file's that starts later.
    const long = pageCue(p.w, 'long', {startTime: 0, endTime: 9}), short = pageCue(p.w, 'short', {startTime: 0, endTime: 5});
    const later = pageCue(p.w, 'later', {startTime: 6}), earlier = pageCue(p.w, 'earlier', {startTime: 5.5});
    const first = textTrack([long, short, later], [long, short]), page = textTrack([earlier], []);
    p.setTracks([first, page]);
    await p.trackChange();
    await p.frame(1);
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['long', 'short']);
    first.activeCues = [long, later];
    page.activeCues = [earlier];
    await p.frame(6.5);
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['long', 'earlier', 'later']);
  } finally { p.dom.window.close(); }
});

test('a cue\'s text gives its box the direction the browser reads, ruby text left out', async () => {
  const p = processingPage();
  try {
    await flush();
    // A ruby text before the first strong character of the base text does not count.
    const d = p.w.document;
    const ruby = vttCue({align: 'start', startTime: 0, getCueAsHTML() {
      const base = d.createElement('ruby'), rt = d.createElement('rt'), f = d.createDocumentFragment();
      rt.textContent = 'שלום';
      base.append('12', rt);
      f.append(base, ' hello');
      return f;
    }});
    const hebrew = pageCue(p.w, 'שלום world', {startTime: 1});
    p.setTracks([textTrack([ruby, hebrew])]);
    await p.trackChange();
    await p.frame(0.04);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.deepEqual(captionBoxes(p).map(b => [b.textContent, b.style.direction, b.style.width]),
      [['12שלום hello', 'ltr', '100%'], ['שלום world', 'rtl', '100%']]);
  } finally { p.dom.window.close(); }
});

test('cues of kinds the browser does not draw leave the picture on, with nothing drawn', async () => {
  const p = processingPage();
  try {
    await flush();
    const cue = () => pageCue(p.w, 'not shown');
    p.setTracks(['metadata', 'chapters', 'descriptions'].map(kind => textTrack([cue()], undefined, kind)));
    await p.trackChange();
    await p.frame(0.04);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(p.report().video.status, null);
    assert.deepEqual(captionBoxes(p), []);
  } finally { p.dom.window.close(); }
});

test('a cue\'s parts after a timestamp still to come are grey until their time, also between frames', async () => {
  const p = processingPage();
  try {
    await flush();
    const cue = pageCue(p.w, [['span', 'past', 'a'], ' ', ['@', '00:00:00.500'], ['span', 'now', 'b'], ' ',
      ['@', '00:00:05.000'], ['span', 'later', 'c'], ' tail'], {startTime: 0});
    p.setTracks([textTrack([cue])]);
    await p.trackChange();
    p.setTime(1);
    await p.frame(1);
    const colours = () => ['a', 'b', 'c'].map(c => captionBoxes(p)[0].querySelector('.' + c).style.color);
    assert.deepEqual(colours(), ['', '', 'gray']);
    p.setTime(0.2);
    await p.frame(0.2);
    assert.deepEqual(colours(), ['', 'gray', 'gray']);
    p.setTime(6);
    await p.frame(6);
    assert.deepEqual(colours(), ['', '', '']);
    // Playing with no frame to come (a slide show): a timer to the next timestamp turns the part white at its time.
    p.setTime(4.95);
    p.setPaused(false);
    await p.frame(4.95);
    assert.deepEqual(colours(), ['', '', 'gray']);
    p.setTime(5.1);
    await new Promise(resolve => setTimeout(resolve, 120));
    await flush();
    assert.deepEqual(colours(), ['', '', '']);
  } finally { p.dom.window.close(); }
});

test('the browser\'s subtitles keep the picture off, with the reason, where the layer cannot draw them as the browser does',
  async () => {
  const plain = w => pageCue(w, 'text');
  const sheet = rules => ({cssRules: rules, media: {mediaText: ''}});
  const adopt = (p, sheets) => Object.defineProperty(p.w.document, 'adoptedStyleSheets', {value: sheets, configurable: true});
  for (const [name, options, cues, setup, text] of [
    ['no reading of Windows\' caption style (no browser connection, not Windows)', {windows: null}, plain, null,
      "Off · the browser's subtitles would be covered"],
    ['a region', {}, w => pageCue(w, 'text', {region: {id: 'r'}}), null, "Off · the subtitles' placement cannot be matched"],
    ['a WebVTT file\'s track whose file cannot be read again', {}, plain,
      (p, track) => p.video.append(trackElement(p.w, track, 'https://video.example/subs.vtt')),
      "Off · the site's subtitle style cannot be read"],
    ['the page styles the cues', {}, plain, 'video::cue { color: yellow }', "Off · the site's subtitle style cannot be matched"],
    ['the page styles the browser\'s subtitle box', {}, plain, '#box > video::-webkit-media-text-track-container { transform: none }',
      "Off · the site's subtitle style cannot be matched"],
    ['in a media rule that applies', {}, plain, '@media screen { #box ::cue(b) { color: red } }',
      "Off · the site's subtitle style cannot be matched"],
    ['under @supports that holds', {}, plain, '@supports (display: grid) { video::cue { color: red } }',
      "Off · the site's subtitle style cannot be matched"],
    ['a nested rule', {}, plain, '#box { & video::cue { color: red } }', "Off · the site's subtitle style cannot be matched"],
    ['an adopted sheet, through an import, nested in a media rule and a layer', {}, plain,
      p => { adopt(p, [sheet([{styleSheet: sheet([{media: {mediaText: 'screen'}, cssRules: [
        {cssRules: [{selectorText: '#box', cssRules: [{selectorText: '& > video::cue', cssRules: []}]}]}]}]), media: {mediaText: ''}}])]); },
      "Off · the site's subtitle style cannot be matched"],
    ['another site\'s sheet the extension cannot read, nor read again', {}, plain,
      p => adopt(p, [{href: 'https://cdn.example/a.css', media: {mediaText: ''},
        get cssRules() { throw new p.w.DOMException('x', 'SecurityError'); }}]),
      "Off · the site's subtitle style cannot be read"],
    ['the shadow root the video is in', {}, plain,
      p => { p.video.getRootNode = () => ({styleSheets: [sheet([{selectorText: 'video::cue', cssRules: []}])]}); },
      "Off · the site's subtitle style cannot be matched"],
  ]) {
    const p = processingPage(options);
    try {
      p.w.matchMedia = query => ({matches: query === 'screen'});
      p.w.CSS.supports = condition => condition === '(display: grid)';
      await flush();
      assert.equal(p.canvas().style.visibility, 'visible', name);
      const track = textTrack([pageCue(p.w, 'first'), cues(p.w)], []);
      // A cue of the track the layer cannot place keeps the picture off while the track shows, shown or not.
      p.setTracks([track]);
      if (typeof setup === 'string') p.w.document.head.append(Object.assign(p.w.document.createElement('style'), {textContent: setup}));
      else setup?.(p, track);
      await p.trackChange();
      await p.frame(0.04);
      await flush();
      await p.frame(0.06);
      assert.equal(p.canvas().style.visibility, 'hidden', name);
      assert.equal(p.report().video.status, text, name);
      assert.deepEqual(captionBoxes(p), [], name);
    } finally { p.dom.window.close(); }
  }
  // Rules for another video's cues, for another medium, under @supports that does not hold, disabled, of the document
  // where the video is in a shadow root, or of another kind leave the picture on and the cues drawn.
  const p = processingPage();
  try {
    p.w.matchMedia = query => ({matches: query === 'screen'});
    p.w.CSS.supports = condition => condition === '(display: grid)';
    await flush();
    const cue = pageCue(p.w, 'text'), track = textTrack([cue]);
    p.setTracks([track]);
    for (const css of ['#other::cue { color: red }', '@media print { video::cue { color: red } }', 'video { color: red }',
      '@supports (display: none-such) { video::cue { color: red } }', '.y { & video::cue { color: red } }'])
      p.w.document.head.append(Object.assign(p.w.document.createElement('style'), {textContent: css}));
    adopt(p, [{...sheet([{selectorText: 'video::cue', cssRules: []}]), disabled: true},
      // Imports for another medium, or under @supports that does not hold.
      sheet([{styleSheet: sheet([{selectorText: 'video::cue', cssRules: []}]), media: {mediaText: 'print'}},
        {styleSheet: sheet([{selectorText: 'video::cue', cssRules: []}]), media: {mediaText: ''}, supportsText: '(display: none-such)'}])]);
    await p.trackChange();
    await p.frame(0.04);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['text']);
    const inShadow = processingPage();
    try {
      await flush();
      inShadow.w.document.head.append(Object.assign(inShadow.w.document.createElement('style'), {textContent: 'video::cue { color: red }'}));
      inShadow.video.getRootNode = () => ({styleSheets: []});
      inShadow.setTracks([textTrack([pageCue(inShadow.w, 'text')])]);
      await inShadow.trackChange();
      await inShadow.frame(0.04);
      assert.equal(inShadow.canvas().style.visibility, 'visible', 'the document\'s rules do not reach into a shadow root');
    } finally { inShadow.dom.window.close(); }
    // A rule the page writes into a sheet it has, or a cue it adds that the layer cannot place: off at the next frame.
    p.w.document.styleSheets[0].insertRule('#box video::cue { color: red }');
    await p.frame(0.08);
    assert.equal(p.report().video.status, "Off · the site's subtitle style cannot be matched");
    p.w.document.styleSheets[0].deleteRule(0);
    await p.frame(0.12);
    assert.equal(p.report().video.status, null);
    track.cues = [cue, pageCue(p.w, 'in a region', {region: {id: 'r'}})];
    await track.cuechange();
    await p.frame(0.16);
    assert.equal(p.report().video.status, "Off · the subtitles' placement cannot be matched");
  } finally { p.dom.window.close(); }
});

// A page's fetch as the test answers it (`answers`: {url: [content type, text or bytes, ok, status]}, else no answer),
// each call kept in `asked` as [url, options]; `held`: a promise each answer waits for.
function pageFetch(answers, held = null) {
  const asked = [];
  const fetch = async (url, options) => {
    asked.push([url, {...options}]);
    await held;
    const answer = answers[url];
    if (!answer) throw new TypeError('Failed to fetch');
    const bytes = typeof answer[1] === 'string' ? new TextEncoder().encode(answer[1]) : answer[1];
    return {ok: answer[2] ?? true, status: answer[3] ?? (answer[2] === false ? 500 : 200),
      headers: {get: name => name.toLowerCase() === 'content-type' ? answer[0] : null},
      text: async () => new TextDecoder().decode(bytes), arrayBuffer: async () => bytes.slice().buffer};
  };
  return {asked, fetch, count: url => asked.filter(a => a[0] === url).length};
}
const READ_AGAIN = {credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'force-cache', redirect: 'error'};
const READ_ELSEWHERE = {via: 'worker'};
const READING = "Off · reading the site's subtitles", UNREAD = "Off · the site's subtitle style cannot be read";
const STYLED = "Off · the site's subtitle style cannot be matched";
// A <track> as the browser keeps it: its text track, address (`src`, or a function giving it) and load state (`state()`).
const trackElement = (w, track, src, state = () => 2) => Object.defineProperties(w.document.createElement('track'),
  {track: {value: track}, src: typeof src === 'function' ? {get: src} : {value: src}, readyState: {get: state}});

test('another site\'s sheet the page cannot read is read again by the worker, from an opaque origin, once the layer would draw, once for the page; its rules count as the page\'s own, decoded as the browser decodes it',
  async () => {
  const CDN = 'https://cdn.example/';
  const latin = text => Uint8Array.from(text, c => c.charCodeAt(0));
  const net = pageFetch({[CDN + 'font.css']: ['text/css', '@font-face { font-family: X; src: url(x.woff2) }\n.title { color: red }'],
    [CDN + 'cue.css']: ['text/css; charset=utf-8', '@import url(rule.css) screen;\n@import url(print.css) print;\n.a { color: red }'],
    [CDN + 'rule.css']: ['text/css', 'video::cue { color: red }'], [CDN + 'print.css']: ['text/css', 'video::cue { color: blue }'],
    [CDN + 'page.html']: ['text/html', '<html>sign in</html>'], [CDN + 'gone.css']: ['text/css', '', false],
    [CDN + 'loop.css']: ['text/css', '@import url(round.css);\n.a { color: red }'],
    [CDN + 'round.css']: ['text/css', '@import url(loop.css);\n.b { color: red }'],
    [CDN + 'far.css']: ['text/css', '@import url(https://other.example/rule.css);\n.a { color: red }'],
    'https://other.example/rule.css': ['text/css', 'video::cue { color: red }'],
    // Each styles the cues of the box `.vidé` only where it is decoded as the browser decodes it.
    [CDN + 'latin.css']: ['text/css; charset=windows-1252', latin('.vidé video::cue { color: red }')],
    [CDN + 'marked.css']: ['text/css; charset=windows-1252', new Uint8Array([0xEF, 0xBB, 0xBF,
      ...new TextEncoder().encode('.vidé video::cue { color: red }')])],
    [CDN + 'declared.css']: ['text/css', latin('@charset "iso-8859-1";\n.vidé video::cue { color: red }')],
    [CDN + 'labelled.css']: ['text/css; charset=ISO-8859-1', latin('.vidé video::cue { color: red }')],
    [CDN + 'parent.css']: ['text/css; charset=windows-1252', '@import url(child.css);'],
    [CDN + 'child.css']: ['text/css', latin('.vidé video::cue { color: red }')],
    [CDN + 'plain.css']: ['text/css', '.vidé video::cue { color: red }'],
    [CDN + 'page-latin.css']: ['text/css', latin('.vidé video::cue { color: red }')],
    [CDN + 'dead.html']: ['text/html', '<html>Not Found</html>', false, 404], [CDN + 'gone410.css']: ['text/css', '', false, 410],
    [CDN + 'forbidden.css']: ['text/css', '', false, 403],
    [CDN + 'dead-import.css']: ['text/css', '@import url(nothing.css);\n.a { color: red }'],
    [CDN + 'nothing.css']: ['text/html', 'Not Found', false, 404],
    [CDN + 'half.css']: ['text/css', '@import url(nothing.css);\nvideo::cue { color: red }']});
  const p = processingPage({fetch: net.fetch});
  try {
    p.w.matchMedia = query => ({matches: query === 'screen'});
    await flush();
    const closed = (href, ownerNode = null) => ({href, ownerNode, media: {mediaText: ''},
      get cssRules() { throw new p.w.DOMException('x', 'SecurityError'); }});
    const adopt = sheets => Object.defineProperty(p.w.document, 'adoptedStyleSheets', {value: sheets, configurable: true});
    const settle = async () => {
      for (let i = 0; i < 4; i++) {
        await p.frame(0.5 + i * 0.02);
        await flush();
      }
    };
    const font = closed(CDN + 'font.css');
    adopt([font]);
    const track = textTrack([pageCue(p.w, 'text')]);
    // Nothing read while no subtitles show.
    await p.frame(0.02);
    assert.deepEqual(net.asked, []);
    p.setTracks([track]);
    await p.trackChange();
    await p.frame(0.04);
    assert.deepEqual(net.asked, [[CDN + 'font.css', READ_ELSEWHERE]], 'asked of the worker');
    await flush();
    await p.frame(0.08);
    assert.equal(p.report().video.status, null, 'a sheet that only loads a font');
    for (let i = 0; i < 3; i++) {
      await track.cuechange();
      await p.frame(0.12 + i * 0.04);
    }
    // Once for the page's life: the page adding the sheet anew asks for nothing.
    adopt([closed(CDN + 'font.css')]);
    await p.frame(0.26);
    assert.equal(net.asked.length, 1, 'once for the page');
    // A rule for the subtitles through an import that applies, read again too; one for print never read; an import at
    // another origin read as well (nothing of the page goes with it).
    adopt([font, closed(CDN + 'cue.css')]);
    await settle();
    assert.equal(p.report().video.status, STYLED);
    assert.deepEqual(net.asked.map(a => a[0]), [CDN + 'font.css', CDN + 'cue.css', CDN + 'rule.css']);
    adopt([font, closed(CDN + 'far.css')]);
    await settle();
    assert.equal(p.report().video.status, STYLED, 'an import at another origin');
    // Imports that come round to the sheet again, as the browser leaves them: nothing more.
    adopt([font, closed(CDN + 'loop.css')]);
    await settle();
    assert.equal(p.report().video.status, null);
    assert.deepEqual([net.count(CDN + 'loop.css'), net.count(CDN + 'round.css')], [1, 1]);
    // Decoded as the browser decodes it: a BOM over its type's charset, its type's charset, its @charset, an import in
    // its parent's encoding, the page's encoding where nothing says.
    p.w.document.querySelector('#box').className = 'vidé';
    for (const [name, url] of [['a BOM', CDN + 'marked.css'], ['windows-1252', CDN + 'latin.css'],
      ['@charset', CDN + 'declared.css'], ['ISO-8859-1', CDN + 'labelled.css'], ['the parent\'s', CDN + 'parent.css'],
      ['the page\'s', CDN + 'plain.css']]) {
      adopt([font, closed(url)]);
      await settle();
      assert.equal(p.report().video.status, STYLED, name);
      adopt([font]);
      await settle();
    }
    Object.defineProperty(p.w.document, 'characterSet', {value: 'windows-1252', configurable: true});
    adopt([font, closed(CDN + 'page-latin.css')]);
    await settle();
    assert.equal(p.report().video.status, STYLED, 'a page in windows-1252');
    adopt([font]);
    await settle();
    // An address that has nothing (404, 410), a sheet's or an import's whose load the content script did not hear fail:
    // nothing the browser applies, processing on, asked once.
    for (const [name, url] of [['404', CDN + 'dead.html'], ['410', CDN + 'gone410.css'], ['an import at 404', CDN + 'dead-import.css']]) {
      adopt([font, closed(url)]);
      await settle();
      assert.equal(p.report().video.status, null, name);
      adopt([font, closed(url)]);
      await settle();
    }
    assert.deepEqual([CDN + 'dead.html', CDN + 'gone410.css', CDN + 'nothing.css'].map(net.count), [1, 1, 1]);
    // No answer, another type, a refusal (a server error, 403): off with the reason, asked once, also when the page adds the
    // sheet anew.
    for (const [name, url] of [['no answer', CDN + 'none.css'], ['another type', CDN + 'page.html'], ['refused', CDN + 'gone.css'],
      ['forbidden', CDN + 'forbidden.css']]) {
      adopt([font, closed(url)]);
      await settle();
      assert.equal(p.report().video.status, UNREAD, name);
      await new Promise(resolve => setTimeout(resolve, 1100));
      adopt([font, closed(url)]);
      await p.frame(0.7);
      assert.equal(net.count(url), 1, name);
    }
    // A <link> whose `error` came (here an import of its sheet failed, the sheet itself loaded): its sheet read all the
    // same, its own rules counted.
    const link = p.w.document.head.appendChild(p.w.document.createElement('link'));
    link.dispatchEvent(new p.w.Event('error'));
    adopt([font, closed(CDN + 'half.css', link)]);
    await settle();
    assert.equal(p.report().video.status, STYLED, 'a sheet whose import failed');
    assert.deepEqual([net.count(CDN + 'half.css'), net.count(CDN + 'nothing.css')], [1, 1], 'its import once for the page');
  } finally { p.dom.window.close(); }
});

test('nothing is read where the layer would not draw; a reading still to come keeps the picture off only with a cue to show',
  async () => {
  const FILE = 'https://video.example/subs.vtt', SHEET = 'https://cdn.example/font.css';
  const net = pageFetch({[FILE]: ['text/vtt', 'WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nplain\n'], [SHEET]: ['text/css', '.a {}']});
  for (const [name, options, setup, status] of [
    ['no reading of Windows\' caption style', {windows: null}, null, "Off · the browser's subtitles would be covered"],
    ['a mirrored video', {}, p => { p.video.style.transform = 'scaleX(-1)'; }, 'Off · the site turns, skews or mirrors the video'],
    ['a picture with no size', {}, p => { p.state.rect = [0, 360]; }, 'Off · the picture has no visible size'],
    ['a video at no opacity', {}, p => { p.video.style.opacity = '0'; }, null],
    ['a canvas the browser does not configure', {canvasFormats: []}, null, 'Off · this browser cannot show the processed picture'],
    ['Compare original', {}, p => { p.w.LuxAcrisProcessing.setCompare(true); }, null]]) {
    const p = processingPage({...options, fetch: net.fetch});
    try {
      await flush();
      setup?.(p);
      Object.defineProperty(p.w.document, 'adoptedStyleSheets', {value: [{href: SHEET, media: {mediaText: ''},
        get cssRules() { throw new p.w.DOMException('x', 'SecurityError'); }}], configurable: true});
      const track = textTrack([pageCue(p.w, 'plain', {startTime: 1, endTime: 5, text: 'plain'})]);
      p.video.append(trackElement(p.w, track, FILE));
      p.setTracks([track]);
      await p.trackChange();
      for (let i = 0; i < 3; i++) {
        await p.frame(0.04 * (i + 1));
        await flush();
      }
      assert.equal(p.report().video.status, status, name);
      assert.deepEqual(net.asked, [], name);
      // Back to the processed picture: read now.
      if (name === 'Compare original') {
        p.w.LuxAcrisProcessing.setCompare(false);
        for (let i = 0; i < 3; i++) {
          await p.frame(0.2 + 0.04 * i);
          await flush();
        }
        assert.deepEqual(net.asked.map(a => a[0]).sort(), [SHEET, FILE].sort());
        net.asked.length = 0;
      }
      // The sheet gone before the layer could draw: its address, wanted by an earlier draw, is never read.
      if (name !== 'a mirrored video') continue;
      Object.defineProperty(p.w.document, 'adoptedStyleSheets', {value: [], configurable: true});
      p.video.style.transform = '';
      for (let i = 0; i < 3; i++) {
        await p.frame(0.2 + 0.04 * i);
        await flush();
      }
      assert.equal(p.report().video.status, null);
      assert.deepEqual(net.asked.map(a => a[0]), [FILE]);
      net.asked.length = 0;
    } finally { p.dom.window.close(); }
  }
  // With no cue to show, a reading still to come leaves the picture processed; a cue to show waits for it.
  let answer = null;
  const held = pageFetch({[FILE]: ['text/vtt', 'WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nplain\n']},
    new Promise(resolve => { answer = resolve; }));
  const p = processingPage({fetch: held.fetch});
  try {
    await flush();
    const cue = pageCue(p.w, 'plain', {startTime: 1, endTime: 5, text: 'plain'}), track = textTrack([cue], []);
    p.video.append(trackElement(p.w, track, FILE));
    p.setTracks([track]);
    await p.trackChange();
    await p.frame(0.04);
    assert.deepEqual(held.asked.map(a => a[0]), [FILE]);
    assert.equal(p.report().video.status, null, 'no cue to show');
    assert.equal(p.canvas().style.visibility, 'visible');
    track.activeCues = [cue];
    await track.cuechange();
    await p.frame(1.04);
    assert.equal(p.report().video.status, READING, 'a cue to show');
    assert.deepEqual(captionBoxes(p), []);
    answer();
    await flush();
    assert.equal(p.report().video.status, null);
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['plain']);
  } finally { p.dom.window.close(); }
});

test('a subtitle file the browser shows is read again once the browser loaded it and the layer would draw: its cues where the browser places them, its STYLE blocks as the page\'s rules',
  async () => {
  const FILE = 'https://video.example/subs.vtt';
  let answer = null;
  const text = 'WEBVTT\n\n1\n00:00:01.000 --> 00:00:05.000 line:70%,end position:30%,line-left\nfrom the file\n\n' +
    '00:00:01.000 --> 00:00:05.000\nplain\n';
  const net = pageFetch({[FILE]: ['text/vtt', text], 'https://video.example/styled.vtt':
    ['text/plain', 'WEBVTT\n\nSTYLE\n::cue { color: lime }\n\n00:00:01.000 --> 00:00:05.000\nplain\n'],
    'https://video.example/other.vtt': ['text/vtt', 'not a WebVTT file'],
    'https://video.example/importing.vtt': ['text/vtt', 'WEBVTT\n\nSTYLE\n@import url(more.css);\n\n00:00:01.000 --> 00:00:05.000\nplain\n'],
    'blob:https://video.example/0b1d': ['', 'WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nplain\n'],
    'https://video.example/late.vtt': ['text/vtt', 'WEBVTT\n00:00:01.000 --> 00:00:05.000 line:70%,center\nplain\n'],
    'https://video.example/old/subs.vtt': ['text/vtt', 'WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nplain\n'],
    'https://video.example/missing.vtt': ['text/html', 'Not Found', false, 404],
    'https://video.example/unheard.vtt': ['text/vtt', 'WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nplain\n'],
    'blob:https://video.example/5e1f': ['', 'WEBVTT\n\nSTYLE\n@import url(more.css);\n\n00:00:01.000 --> 00:00:05.000\nplain\n']},
    new Promise(resolve => { answer = resolve; }));
  const p = processingPage({fetch: net.fetch});
  try {
    await flush();
    const boxes = [], cueBox = p.w.LuxAcrisLogic.cueBox;
    p.w.LuxAcrisLogic.cueBox = (cue, direction, before, file) => {
      boxes.push([cue.text, file && {...file}]);
      return cueBox(cue, direction, before, file);
    };
    const fileCue = pageCue(p.w, 'from the file', {id: '1', startTime: 1, endTime: 5, text: 'from the file', line: 70,
      snapToLines: false, position: 30});
    const plain = pageCue(p.w, 'plain', {startTime: 1, endTime: 5, text: 'plain'});
    const track = textTrack([fileCue, plain], [fileCue, plain], 'subtitles', 'hidden');
    p.video.append(trackElement(p.w, track, FILE));
    p.setTracks([track]);
    await p.trackChange();
    await p.frame(0.04);
    assert.deepEqual(net.asked, [], 'nothing read while the track is hidden');
    track.mode = 'showing';
    await p.trackChange();
    await p.frame(0.08);
    assert.deepEqual(net.asked, [[FILE, READ_AGAIN]]);
    assert.equal(p.report().video.status, READING, 'while it is read');
    // The file's reading draws again as it comes, with no frame of the video's (a paused one has none).
    answer();
    await flush();
    assert.equal(p.report().video.status, null);
    await p.frame(0.12);
    assert.deepEqual(boxes.filter(b => b[1] !== undefined || b[0] === 'plain'),
      [['from the file', {lineAlign: 'end', positionAlign: 'line-left'}], ['plain', {lineAlign: 'start', positionAlign: 'auto'}]]);
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['from the file', 'plain']);
    // The page edits a cue it read: the alignments its file gave it stay, as in the browser.
    fileCue.text = 'edited';
    fileCue.getCueAsHTML = () => { const f = p.w.document.createDocumentFragment(); f.append('edited'); return f; };
    await p.frame(0.16);
    assert.deepEqual(boxes.at(-1), ['edited', {lineAlign: 'end', positionAlign: 'line-left'}]);
    assert.equal(net.asked.length, 1, 'once for the page');
    // A cue its file does not have (the page added it): its alignments are not known.
    track.cues = [fileCue, plain, pageCue(p.w, 'added', {startTime: 1, endTime: 5, text: 'added'})];
    await track.cuechange();
    await p.frame(0.2);
    assert.equal(p.report().video.status, "Off · the subtitles' placement cannot be matched");
    track.cues = [fileCue, plain];
    await track.cuechange();
    await p.frame(0.24);
    assert.equal(p.report().video.status, null);
    // A track loaded while hidden and then shown (a language switch): its cue, drawn at once from the layer's last
    // style, is laid out again with its file's alignments when they come.
    const late = pageCue(p.w, 'plain', {startTime: 1, endTime: 5, text: 'plain', line: 70, snapToLines: false});
    const other = textTrack([late], [late], 'subtitles', 'hidden');
    p.video.append(trackElement(p.w, other, 'https://video.example/late.vtt'));
    p.setTracks([track, other]);
    await p.trackChange();
    await p.frame(0.26);
    track.mode = 'hidden';
    other.mode = 'showing';
    await p.trackChange();
    for (let i = 0; i < 3; i++) {
      await p.frame(0.3 + i * 0.02);
      await flush();
    }
    assert.equal(p.report().video.status, null);
    assert.deepEqual(boxes.filter(b => b[0] === 'plain').at(-1), ['plain', {lineAlign: 'center', positionAlign: 'auto'}]);
    // A file with a STYLE block, one whose STYLE imports (left out, as the browsers leave them), one that is no WebVTT
    // file, one with no answer, one the browser loaded that answers the read 404, a blob: file; a track the browser could
    // not load; an address naming no file.
    for (const [src, status] of [['https://video.example/styled.vtt', "Off · the site's subtitle style cannot be matched"],
      ['https://video.example/importing.vtt', null], ['https://video.example/other.vtt', UNREAD],
      ['https://video.example/none.vtt', UNREAD], ['https://video.example/missing.vtt', UNREAD],
      ['blob:https://video.example/0b1d', null], ['', UNREAD],
      ['javascript:void 0', UNREAD]]) {
      const own = textTrack([plain]);
      p.video.replaceChildren(trackElement(p.w, own, src));
      p.setTracks([own]);
      await p.trackChange();
      await p.frame(0.4);
      await flush();
      await p.frame(0.44);
      await flush();
      assert.equal(p.report().video.status, status, src);
    }
    assert.deepEqual([net.count('https://video.example/more.css'), net.count(''), net.count('javascript:void 0')], [0, 0, 0]);
    // A track the browser could not load, with a cue the page gave it: a page's track, its file never read.
    const failed = textTrack([plain]);
    p.video.replaceChildren(trackElement(p.w, failed, 'https://video.example/failed.vtt', () => 3));
    p.setTracks([failed]);
    await p.trackChange();
    await p.frame(0.5);
    await flush();
    assert.equal(p.report().video.status, null, 'a track the browser could not load');
    assert.deepEqual(captionBoxes(p).map(b => b.textContent), ['plain']);
    assert.equal(net.count('https://video.example/failed.vtt'), 0);
    // A track the browser loaded at one address and whose address changed since (the page's <base>): read where it was
    // loaded; one whose load the content script did not hear (before it started): read at its address.
    let address = 'https://video.example/old/subs.vtt';
    const moved = textTrack([plain]), movedElement = trackElement(p.w, moved, () => address);
    p.video.replaceChildren(movedElement);
    movedElement.dispatchEvent(new p.w.Event('load'));
    address = 'https://video.example/new/subs.vtt';
    p.setTracks([moved]);
    await p.trackChange();
    await p.frame(0.52);
    await flush();
    await p.frame(0.54);
    assert.equal(p.report().video.status, null);
    assert.deepEqual([net.count('https://video.example/old/subs.vtt'), net.count('https://video.example/new/subs.vtt')], [1, 0]);
    const unheard = textTrack([plain]);
    p.video.replaceChildren(trackElement(p.w, unheard, 'https://video.example/unheard.vtt'));
    p.setTracks([unheard]);
    await p.trackChange();
    await p.frame(0.56);
    await flush();
    await p.frame(0.57);
    assert.equal(p.report().video.status, null, 'a load not heard');
    assert.equal(net.count('https://video.example/unheard.vtt'), 1);
    // A blob: file whose STYLE block imports at an address relative to it: the import left out, as the browsers do.
    const blob = textTrack([plain]);
    p.video.replaceChildren(trackElement(p.w, blob, 'blob:https://video.example/5e1f'));
    p.setTracks([blob]);
    await p.trackChange();
    await p.frame(0.58);
    await flush();
    await p.frame(0.59);
    assert.equal(p.report().video.status, null, 'a blob: file\'s STYLE import');
    // A track the browser is loading: read once its load ends well, at its load, with no frame.
    let state = 1;
    const loading = textTrack([], []);
    const element = trackElement(p.w, loading, 'https://video.example/loading.vtt', () => state);
    p.video.replaceChildren(element);
    p.setTracks([loading]);
    await p.trackChange();
    await p.frame(0.6);
    assert.equal(net.count('https://video.example/loading.vtt'), 0, 'before the browser loaded it');
    state = 2;
    element.dispatchEvent(new p.w.Event('load'));
    await flush();
    assert.equal(net.count('https://video.example/loading.vtt'), 1, 'at its load');
  } finally { p.dom.window.close(); }
});

test('the subtitles take the canvas\'s place in the page: its stacking and its fixed position', async () => {
  const p = processingPage();
  try {
    await flush();
    p.video.style.position = 'fixed';
    p.video.style.zIndex = '5';
    p.setTracks([textTrack([pageCue(p.w, 'text')])]);
    await p.trackChange();
    await p.frame(0.04);
    const host = p.canvas().nextSibling;
    assert.deepEqual([host.style.position, host.style.zIndex], ['fixed', '5']);
    assert.deepEqual([host.style.position, host.style.zIndex], [p.canvas().style.position, p.canvas().style.zIndex]);
    // A site that moves its video to another container (a theatre mode): the canvas goes with it, and the layer after it.
    const theatre = p.w.document.body.appendChild(p.w.document.createElement('div'));
    theatre.append(p.video);
    await p.frame(0.08);
    assert.equal(p.canvas().parentNode, theatre);
    assert.equal(p.canvas().nextSibling, host);
  } finally { p.dom.window.close(); }
});

test('a stage the GPU has no memory for is off with its reason, and an uncaught GPU error stops drawing', async () => {
  const p = processingPage({site: {on: true, deband: 'quality', double: 'on'}, double: true, rect: [3840, 2160],
    oom: ['double']});
  try {
    await flush();
    const r = p.report();
    assert.equal(r.video.stages.deband, 'On');
    assert.equal(r.video.stages.double, 'On · Bilinear (Upscale off · could not be loaded; reload the page to try again; Double off · not enough GPU memory)');
    assert.deepEqual([...r.video.running], ['deband']);
    assert.equal(p.scopes.length, 0, 'every error scope pushed was popped');
    const stored = Object.entries(p.local.gates).find(([k]) => k.endsWith('deband:quality+double:on@3840x2160|failed'))[1];
    assert.equal(stored.fail, 'gpu-memory');
    assert.equal(p.canvas().style.visibility, 'visible');
    p.raise('validation', 'Invalid CommandBuffer');
    await p.frame(0.04);
    assert.equal(p.canvas().style.visibility, 'hidden');
    assert.equal(p.report().video.status, 'Off · the GPU could not run it');
  } finally { p.dom.window.close(); }
});

test('a stage whose final chain cannot be made is off with its reason, and the others run', async () => {
  const site = {on: true, deband: 'quality', double: 'on'};
  const first = processingPage({site, double: true, rect: [3840, 2160]});
  let gates;
  try { await flush(); gates = JSON.parse(JSON.stringify(first.local.gates)); } finally { first.dom.window.close(); }
  // Timed before, so the chain that runs is made untimed: Double's has no memory now. The chain without it is
  // timed then.
  const p = processingPage({site, double: true, rect: [3840, 2160], gates, oom: ['double']});
  try {
    await flush();
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['deband']);
    const r = p.report();
    assert.equal(r.video.status, null);
    assert.equal(r.video.stages.deband, 'On');
    assert.equal(r.video.stages.double, 'On · Bilinear (Upscale off · could not be loaded; reload the page to try again; Double off · not enough GPU memory)');
    assert.deepEqual([...r.video.running], ['deband']);
    const stored = Object.entries(p.local.gates).find(([k]) => k.endsWith('deband:quality+double:on@3840x2160|failed'))[1];
    assert.equal(stored.fail, 'gpu-memory');
    assert.ok(Object.entries(p.local.gates).find(([k]) => k.endsWith('deband:quality+double:on@3840x2160'))[1].ms > 0,
      'the reading that passed is kept');
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(p.scopes.length, 0);
  } finally { p.dom.window.close(); }
  // The device is lost while that chain is made: the lost device's reason stays.
  const q = processingPage({site, double: true, rect: [3840, 2160], gates, oom: ['double'], slowCreate: 20});
  try {
    await settle();
    q.lose();
    await flush();
    assert.equal(q.report().video.status, 'Off · the GPU stopped; reload the page to try again');
    assert.ok(Object.values(q.local.gates).every(g => g.ms > 0), 'nothing stored for a lost device');
  } finally { q.dom.window.close(); }
});

test('an error a draw makes during a build is the draw\'s, not the build\'s', async () => {
  const site = {on: true, restore: 'detail', deband: 'quality'}, cost = {restore: 20, deband: 3};
  // Every chain timed first (at both speeds), so the build below only makes a chain.
  const first = processingPage({site, cost});
  let gates;
  try {
    await flush();
    for (let i = 0; i < 14; i++) await first.frame(i / 30);
    first.video.playbackRate = 2;
    await first.event('ratechange');
    for (let i = 0; i < 14; i++) await first.frame(1 + i / 30);
    gates = JSON.parse(JSON.stringify(first.local.gates));
    assert.equal(Object.keys(gates).length, 3);
  } finally { first.dom.window.close(); }
  const p = processingPage({site, cost, gates, slowCreate: 400});
  try {
    await flush(3000);
    p.video.playbackRate = 2;
    await p.event('ratechange');
    for (let i = 0; i < 14; i++) await p.frame(i / 30);
    await flush(3000);
    for (let i = 14; i < 16; i++) await p.frame(i / 30);
    assert.deepEqual([...p.report().video.running], ['deband']);
    // Normal speed: Restore fits again, and its chain is made while the chain that fits draws.
    p.video.playbackRate = 1;
    await p.event('ratechange');
    for (let i = 0; i < 4; i++) await p.frame(1 + i / 30);
    // The chain's scopes and the stage's own.
    assert.ok(p.counts.creating > 0 && p.scopes.length === 4, `a build is making its chain (${p.scopes.length})`);
    p.state.drawError = true;
    await p.frame(1.2);
    assert.equal(p.report().video.status, 'Off · the GPU could not run it');
    await flush(3000);
    assert.ok(Object.values(p.local.gates).every(g => g.ms > 0), JSON.stringify(p.local.gates));
    assert.equal(p.scopes.length, 0);
  } finally { p.dom.window.close(); }
});

test('the interval is not checked again while the video is being read again', async () => {
  let release = null, page;
  const runtime = {id: 'ext', sendMessage: message => new Promise(resolve => {
    release = () => {
      page.w.LuxAcrisDouble = {activate: 1.6, create: async () => ({doubles: true, encode() {}, destroy() {}}), available: () => null};
      resolve({ok: true});
    };
  })};
  page = processingPage({site: {on: true, deband: 'quality'}, runtime, rect: [3840, 2160],
    stages: ['deband','restore','upscale','downscale']});
  try {
    await flush();
    for (let i = 0; i < 14; i++) await page.frame(i / 30);
    const timed = page.counts.timed.length;
    await page.change({on: true, restore: 'detail', double: 'on'});
    assert.equal(page.canvas().style.visibility, 'hidden');
    // Double's script is still on its way; a new source starts the frame count again.
    await page.event('loadeddata');
    for (let i = 0; i < 6; i++) await page.frame(1 + i / 30);
    assert.equal(page.counts.timed.length, timed, 'nothing built for the settings before the video is read');
    assert.equal(page.canvas().style.visibility, 'hidden');
    release();
    await flush();
    for (let i = 0; i < 4; i++) await page.frame(2 + i / 30);
    assert.equal(page.report().video.stages.double, 'On · Double');
    assert.equal(page.report().video.stages.restore, 'On');
  } finally { page.dom.window.close(); }
});

test('one build runs at a time, and a rate change measures the frame interval again', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'}, cost: {restore: 20, deband: 3},
    slowCreate: 300});
  try {
    await flush(2000);
    assert.equal(p.report().video.stages.restore, 'On');
    // Twice the speed halves the interval (Restore no longer fits), and back: each change starts
    // a build while the one before may still be making its stages.
    for (let round = 0; round < 6; round++) {
      p.video.playbackRate = round % 2 ? 1 : 2;
      await p.event('ratechange');
      assert.equal(p.report().video.fps, null, 'the interval is measured again');
      for (let i = 0; i < 14; i++) {
        await p.frame(round + i / 30);
        // A setting changed while a build makes its stages.
        if (round === 2 && i === 5) await p.change({on: true, restore: 'detail', deband: 'quality', contrast: 105});
      }
    }
    await flush(3000);
    assert.equal(p.counts.maxCreating, 1, 'stages made by one build at a time');
    assert.equal(p.counts.timed.length, Object.keys(p.local.gates).length, 'each chain timed once');
    assert.equal(p.scopes.length, 0);
    assert.equal(p.report().video.stages.restore, 'On', 'back at normal speed');
    assert.deepEqual([...p.report().video.running], ['restore', 'deband', 'levels']);
  } finally { p.dom.window.close(); }
});

test('the resolution switch keeps no old picture on screen while the new chain is made', async () => {
  const first = processingPage();
  let gates;
  try {
    await flush();
    first.setSize([1280, 720]);
    await first.frame(0.04);
    await flush();
    gates = JSON.parse(JSON.stringify(first.local.gates));
    assert.equal(Object.keys(gates).length, 2, 'both sizes timed');
  } finally { first.dom.window.close(); }
  const p = processingPage({gates, slowCreate: 200});
  try {
    await flush(1000);
    assert.equal(p.canvas().style.visibility, 'visible');
    p.setSize([1280, 720]);
    const before = p.counts.submits;
    await p.frame(0.04);
    p.video.dispatchEvent(new p.w.Event('resize'));
    await flush(60);
    assert.equal(p.canvas().style.visibility, 'hidden', 'the old picture is not shown at the new size');
    assert.equal(p.counts.submits, before, 'nothing drawn with the old chain');
    await flush(1000);
    await p.frame(0.08);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(p.report().video.width, 1280);
  } finally { p.dom.window.close(); }
});

test('a new source in the same element is checked again', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.equal(p.canvas().style.visibility, 'visible');
    // A new source in the same element: HDR now.
    p.state.transfer = 'pq';
    p.setReady(0);
    await p.event('emptied');
    assert.equal(p.canvas().style.visibility, 'hidden');
    p.setReady(4);
    await p.event('loadeddata');
    assert.equal(p.report().video.status, 'Off · HDR video is not processed in the browser');
    // Then a source that cannot be read, then one that can.
    p.state.transfer = 'bt709';
    p.state.frameError = 'SecurityError';
    await p.event('loadeddata');
    assert.equal(p.report().video.status, "Off · this site's video cannot be read");
    p.state.frameError = null;
    await p.event('loadstart');
    await p.event('loadeddata');
    assert.equal(p.report().video.status, null);
    assert.equal(p.report().video.stages.deband, 'On');
  } finally { p.dom.window.close(); }
});

test('a too-slow or failed timing is timed again after a day, and Time again times everything', async () => {
  const day = 864e5;
  const first = processingPage({site: {on: true, deband: 'quality'}});
  let gates;
  try { await flush(); gates = JSON.parse(JSON.stringify(first.local.gates)); } finally { first.dom.window.close(); }
  const key = Object.keys(gates)[0];
  const old = {[key]: {ms: 50, at: Date.now() - 2 * day}};
  const p = processingPage({gates: old});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    await flush(50);
    assert.equal(p.counts.timed.length, 1, 'the day-old slow timing was taken again');
    assert.equal(p.report().video.stages.deband, 'On');
    await p.clearGates();
    assert.equal(p.counts.timed.length, 2, 'Time again');
  } finally { p.dom.window.close(); }
  const fresh = processingPage({gates: {[key]: {ms: 50, at: Date.now()}}});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await fresh.frame(i / 30);
    await flush(50);
    assert.equal(fresh.counts.timed.length, 0);
    assert.equal(fresh.report().video.stages.deband, 'Off · too slow on this GPU (50 ms per frame)');
  } finally { fresh.dom.window.close(); }
});

test('processing stops when the extension is disabled, removed or reloaded', async () => {
  const runtime = {id: 'ext', sendMessage: async () => ({ok: true})};
  const p = processingPage({runtime});
  try {
    await flush();
    assert.ok(p.canvas());
    delete runtime.id;
    await p.frame(0.04);
    assert.equal(p.canvas(), null);
    const before = p.counts.submits;
    await p.frame(0.08);
    assert.equal(p.counts.submits, before);
  } finally { p.dom.window.close(); }
});

test('a paused video\'s overlay follows a layout change', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.equal(p.canvas().style.width, '640px');
    p.state.rect = [960, 540];
    for (const o of p.observers) o.fn([]);
    await flush();
    assert.equal(p.canvas().style.width, '960px');
  } finally { p.dom.window.close(); }
});

test('turning processing off for the site removes the canvas', async () => {
  const p = processingPage();
  try {
    await flush();
    assert.ok(p.canvas());
    await p.change({on: true, deband: 'off'});
    assert.equal(p.canvas()?.style.visibility ?? 'hidden', 'hidden');
    assert.equal(p.report().video.stages.deband, undefined);
    await p.change({on: false});
    assert.equal(p.canvas(), null);
    assert.equal(p.report().video, null);
  } finally { p.dom.window.close(); }
});

test('the chain asks the adapter for the limits its stages use beyond the defaults', async () => {
  let asked = null;
  const limits = {maxStorageBufferBindingSize: 2 ** 31, maxBufferSize: 2 ** 32, maxComputeWorkgroupStorageSize: 32768,
    maxComputeInvocationsPerWorkgroup: 1024, maxComputeWorkgroupSizeY: 1024, maxTextureDimension2D: 16384};
  const adapter = {features: new Set(), limits, info: {}, requestDevice: async d => { asked = d; return {}; }};
  const context = vm.createContext({navigator: {gpu: {requestAdapter: async () => adapter}}});
  vm.runInContext(read('processing/chain.js'), context);
  assert.ok((await context.LuxAcrisChain.open()).device);
  assert.deepEqual({...asked.requiredLimits}, {maxStorageBufferBindingSize: 2 ** 31, maxBufferSize: 2 ** 32,
    maxComputeWorkgroupStorageSize: 32768, maxComputeInvocationsPerWorkgroup: 1024});
});

test('without WebGPU the chain reports no-webgpu', async () => {
  const context = vm.createContext({navigator: {}});
  vm.runInContext(read('processing/chain.js'), context);
  assert.equal((await context.LuxAcrisChain.open()).error, 'no-webgpu');
  context.navigator.gpu = {requestAdapter: async () => null};
  assert.equal((await context.LuxAcrisChain.open()).error, 'no-webgpu');
});

// The real chain over a fake WebGPU device that records the passes encoded: each pass's descriptor
// (attachments, timestamp writes) and its calls (pipelines with their target format, bind groups,
// dispatches; a stage's own dispatch names the stage).
function recordedChain() {
  const textures = [], passes = [];
  let pass = null;
  const usage = {UNIFORM: 1, COPY_DST: 2, STORAGE: 4, COPY_SRC: 8, QUERY_RESOLVE: 16, MAP_READ: 32,
    RENDER_ATTACHMENT: 64, TEXTURE_BINDING: 128, STORAGE_BINDING: 256};
  const context = vm.createContext({navigator: {}, GPUBufferUsage: usage, GPUTextureUsage: usage,
    GPUShaderStage: {COMPUTE: 1, FRAGMENT: 2}, GPUMapMode: {READ: 1}, performance});
  vm.runInContext(read('processing/chain.js'), context);
  const begin = (type, desc) => {
    pass = {type, desc, calls: []};
    passes.push(pass);
    const record = name => (...args) => pass.calls.push([name, ...args]);
    return {setPipeline: record('pipeline'), setBindGroup: record('bind'), dispatchWorkgroups: record('dispatch'),
      draw: record('draw'), end: () => { pass = null; }};
  };
  const device = {
    createShaderModule: d => ({code: d.code}),
    createBindGroupLayout: d => ({entries: d.entries}),
    createPipelineLayout: d => d,
    createComputePipeline: d => ({entry: d.compute.entryPoint}),
    createRenderPipeline: d => ({format: d.fragment.targets[0].format}),
    createSampler: () => ({sampler: true}),
    createBuffer: d => ({label: d.label, destroy() {}}),
    createTexture: d => {
      const t = {size: [...d.size], format: d.format, destroyed: false, destroy() { t.destroyed = true; },
        createView: () => ({of: t})};
      textures.push(t);
      return t;
    },
    createBindGroup: d => ({entries: d.entries}),
    createCommandEncoder: () => ({beginComputePass: d => begin('compute', d), beginRenderPass: d => begin('render', d),
      finish: () => ({}), resolveQuerySet() {}, copyBufferToBuffer() {}}),
    queue: {writeBuffer() {}, writeTexture() {}, submit() {}, onSubmittedWorkDone: async () => {}},
  };
  return {C: context.LuxAcrisChain, device, textures, passes};
}
const BT709 = {kr: 0.2126, kg: 0.7152, kb: 0.0722, yoff: 16 / 255, yscale: 255 / 219, coff: 128 / 255, cscale: 255 / 224};

test('the chain runs an output stage on the picture as shown, then copies it to the target', () => {
  const {C, device, textures, passes} = recordedChain();
  let destroyed = 0;
  const deband = {encode: p => p.dispatchWorkgroups('deband'), destroy: () => destroyed++};
  const sharpen = {shown: true, encode: (p, input, output, w, h) => p.dispatchWorkgroups('sharpen', input, output, w, h),
    destroy: () => destroyed++};
  const video = {width: 1920, height: 1080, colour: BT709};
  const chain = C.create(device, video, [{name: 'deband', stage: deband}, {name: 'sharpen', stage: sharpen}], 'bgra8unorm');
  assert.equal(chain.output, true);
  const target = {target: true}, stamps = {querySet: 'q', begin: 4, end: 5};
  chain.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {size: [2560, 1440]}, stamps);
  assert.deepEqual(passes.map(p => p.type), ['compute', 'render', 'compute', 'render']);
  const [planes, shown, post, blit] = passes;
  // The planes' pass (unpack, the plane stages, pack) writes the beginning timestamp.
  assert.deepEqual(planes.calls.filter(c => c[0] === 'dispatch' && typeof c[1] === 'string').map(c => c[1]), ['deband']);
  assert.deepEqual({...planes.desc.timestampWrites}, {querySet: 'q', beginningOfPassWriteIndex: 4});
  // The picture is shown (the levels, the scale) into the first of two pictures at the size shown.
  const pictures = textures.filter(t => t.format === 'rgba16float' && t.size[0] === 2560);
  assert.deepEqual(pictures.map(t => t.size), [[2560, 1440], [2560, 1440]]);
  assert.equal(shown.desc.colorAttachments[0].view.of, pictures[0]);
  assert.equal(shown.desc.timestampWrites, undefined);
  assert.equal(shown.calls[0][1].format, 'rgba16float');
  // Sharpen reads the first and writes the second at that size; the copy to the target reads the second
  // and writes the end timestamp.
  const [, , input, output, w, h] = post.calls.find(c => c[0] === 'dispatch');
  assert.deepEqual([input.of, output.of, w, h], [pictures[0], pictures[1], 2560, 1440]);
  assert.equal(post.desc.timestampWrites, undefined);
  assert.equal(blit.desc.colorAttachments[0].view, target);
  assert.equal(blit.calls[0][1].format, 'bgra8unorm');
  assert.equal(blit.calls.find(c => c[0] === 'bind')[2].entries[0].resource.of, pictures[1]);
  assert.deepEqual({...blit.desc.timestampWrites}, {querySet: 'q', endOfPassWriteIndex: 5});
  // At the same size the pictures are kept; at another size they are made again.
  chain.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {size: [2560, 1440]});
  assert.equal(textures.filter(t => t.size[0] === 2560).length, 2);
  chain.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {size: [1280, 720]});
  assert.ok(pictures.every(t => t.destroyed));
  chain.destroy();
  assert.equal(destroyed, 2);
  assert.ok(textures.filter(t => t.size[0] === 1280).every(t => t.destroyed));
  // Without an output stage the picture is shown into the target, which writes the end timestamp.
  passes.length = 0;
  const plain = C.create(device, video, [{name: 'deband', stage: deband}], 'bgra8unorm');
  assert.equal(plain.output, false);
  plain.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {}, stamps);
  assert.deepEqual(passes.map(p => p.type), ['compute', 'render']);
  assert.equal(passes[1].desc.colorAttachments[0].view, target);
  assert.deepEqual({...passes[1].desc.timestampWrites}, {querySet: 'q', endOfPassWriteIndex: 5});
  // Sharpen alone: the video frame is shown into the picture, which writes the beginning timestamp.
  passes.length = 0;
  const alone = C.create(device, video, [{name: 'sharpen', stage: sharpen}], 'bgra8unorm');
  alone.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {size: [640, 360]}, stamps);
  assert.deepEqual(passes.map(p => p.type), ['render', 'compute', 'render']);
  assert.deepEqual({...passes[0].desc.timestampWrites}, {querySet: 'q', beginningOfPassWriteIndex: 4});
  assert.equal(passes[0].calls.find(c => c[0] === 'bind')[2].entries[0].resource.frame, true);
  assert.deepEqual({...passes[2].desc.timestampWrites}, {querySet: 'q', endOfPassWriteIndex: 5});
  // No stage (the levels alone): one pass shows the video frame into the target and writes both.
  passes.length = 0;
  const levels = C.create(device, video, [], 'bgra8unorm');
  assert.equal(levels.output, false);
  levels.encode(device.createCommandEncoder(), {frame: true}, 'external', target, {}, stamps);
  assert.deepEqual(passes.map(p => p.type), ['render']);
  assert.equal(passes[0].desc.colorAttachments[0].view, target);
  assert.deepEqual({...passes[0].desc.timestampWrites},
    {querySet: 'q', beginningOfPassWriteIndex: 4, endOfPassWriteIndex: 5});
});

test('after a stage that writes the luma alone, the next stage and the picture read the chroma it read', () => {
  const {C, device, passes} = recordedChain();
  const stage = (name, lumaOnly = false) => ({lumaOnly, destroy() {}, encode: (p, inputs, outputs) =>
    p.dispatchWorkgroups(name, Array.from(inputs, b => b.label), Array.from(outputs, b => b.label))});
  const video = {width: 64, height: 36, colour: BT709};
  const planes = chain => {
    passes.length = 0;
    chain.encode(device.createCommandEncoder(), {frame: true}, 'external', {target: true}, {});
    const pass = passes[0].calls;
    const pack = pass.filter(c => c[0] === 'bind').at(-1)[2].entries;
    return {stages: pass.filter(c => c[0] === 'dispatch' && typeof c[1] === 'string').map(c => c.slice(1)),
      picture: [4, 5].map(b => pack.find(e => e.binding === b).resource.buffer.label)};
  };
  let got = planes(C.create(device, video, [{name: 'deband', stage: stage('deband')},
    {name: 'restore-luma', stage: stage('luma', true)}, {name: 'denoise', stage: stage('other')}], 'bgra8unorm'));
  assert.deepEqual(got.stages, [['deband', ['y0', 'c0'], ['y1', 'c1']], ['luma', ['y1', 'c1'], ['y2', 'c2']],
    ['other', ['y2', 'c1'], ['y1', 'c2']]]);
  assert.deepEqual(got.picture, ['y1', 'c2']);
  got = planes(C.create(device, video, [{name: 'deband', stage: stage('deband')},
    {name: 'restore-luma', stage: stage('luma', true)}], 'bgra8unorm'));
  assert.deepEqual(got.picture, ['y2', 'c1']);
  // Double after it reads that luma, and the doubled picture takes the chroma the luma-only stage read.
  const doubled = {label: 'doubled'};
  got = planes(C.create(device, video, [{name: 'deband', stage: stage('deband')},
    {name: 'restore-luma', stage: stage('luma', true)}, {name: 'double', stage: {doubles: true, output: doubled, destroy() {},
      encode: (p, inputs) => p.dispatchWorkgroups('double', Array.from(inputs, b => b.label))}}], 'bgra8unorm'));
  assert.deepEqual(got.stages.at(-1), ['double', ['y2', 'c1']]);
  assert.deepEqual(got.picture, ['doubled', 'c1']);
});

test('a chain over the frame interval is not drawn while lighter chains are timed', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'},
    cost: {restore: 30, 'restore-luma': 20, deband: 3}, slowTime: 100});
  try {
    await flush(400);
    assert.deepEqual([...p.report().video.running], ['restore', 'deband'], 'paused: the interval is unknown');
    for (let i = 0; i < 4; i++) await p.frame(i / 30);
    // The fourth frame gives the interval: the whole chain (33.5 ms) is over it, and Restore luma only is timed.
    assert.equal(p.report().video.stages.restore, 'Timing this GPU…');
    assert.equal(p.report().video.fit, 'Auto · measuring…');
    const before = p.counts.submits;
    for (let i = 4; i < 6; i++) await p.frame(i / 30);
    assert.equal(p.counts.submits, before, 'nothing drawn with the late chain');
    assert.equal(p.canvas().style.visibility, 'hidden');
    await flush(400);
    await p.frame(6 / 30);
    assert.deepEqual([...p.report().video.running], ['restore-luma', 'deband']);
    assert.equal(p.canvas().style.visibility, 'visible');
    assert.equal(p.report().video.fit, 'Auto · 1 step down');
  } finally { p.dom.window.close(); }
});

test('a chain over the interval stops drawing at once, also where its replacement was timed before', async () => {
  const site = {on: true, restore: 'detail', deband: 'quality'}, cost = {restore: 20, 'restore-luma': 10, deband: 3};
  const first = processingPage({site, cost});
  let gates;
  try {
    await flush();
    for (let i = 0; i < 14; i++) await first.frame(i / 30);
    first.video.playbackRate = 2;
    await first.event('ratechange');
    for (let i = 0; i < 14; i++) await first.frame(1 + i / 30);
    await flush();
    gates = JSON.parse(JSON.stringify(first.local.gates));
  } finally { first.dom.window.close(); }
  const p = processingPage({site, cost, gates, slowCreate: 200});
  try {
    await flush(1000);
    for (let i = 0; i < 6; i++) await p.frame(i / 30);
    await flush(1000);
    assert.deepEqual([...p.report().video.running], ['restore', 'deband']);
    p.video.playbackRate = 2;
    await p.event('ratechange');
    for (let i = 0; i < 4; i++) await p.frame(1 + i / 30);
    // The fourth frame: the whole chain is over the interval; Restore luma only, timed before, is being made.
    assert.ok(p.counts.creating > 0, 'its replacement is being made');
    const before = p.counts.submits;
    for (let i = 4; i < 8; i++) await p.frame(1 + i / 30);
    assert.equal(p.counts.timed.length, 0, 'nothing to time');
    assert.equal(p.counts.submits, before, 'nothing drawn with the late chain');
    assert.equal(p.canvas().style.visibility, 'hidden');
    await flush(2000);
    await p.frame(2);
    assert.deepEqual([...p.report().video.running], ['restore-luma', 'deband']);
  } finally { p.dom.window.close(); }
});

test("a chain whose own buffers cannot be made is off on its last stage for that chain only", async () => {
  const site = {on: true, restore: 'detail', deband: 'quality'}, cost = {restore: 10, deband: 3};
  const first = processingPage({site, cost});
  let gates;
  try { await flush(); gates = JSON.parse(JSON.stringify(first.local.gates)); } finally { first.dom.window.close(); }
  // Timed before: the chain that runs is made untimed, and the device has no memory for its own buffers once.
  const p = processingPage({site, cost, gates});
  const create = p.w.LuxAcrisChain.create;
  let failed = null;
  p.w.LuxAcrisChain.create = (...args) => {
    const chain = create(...args);
    if (!failed) {
      failed = chain;
      p.raise('out-of-memory', 'out of memory');
      const destroy = chain.destroy;
      chain.destroy = () => { chain.destroyed = true; destroy(); };
    }
    return chain;
  };
  try {
    await flush();
    const r = p.report().video;
    assert.equal(failed.destroyed, true, 'the chain that failed is destroyed');
    assert.equal(r.stages.deband, 'Off · not enough GPU memory');
    assert.equal(r.stages.restore, 'On', 'never stepped down for it');
    assert.deepEqual([...r.running], ['restore']);
    const entries = Object.entries(p.local.gates);
    assert.ok(entries.some(([k, e]) => k.endsWith('|restore:detail+deband:quality@640x360') && e.ms > 0));
    assert.deepEqual(entries.filter(([k]) => k.includes('failed')).map(([k, e]) => [k.split('|').slice(-2).join('|'), e.fail]),
      [['restore:detail+deband:quality@640x360|failed', 'gpu-memory']]);
    gates = JSON.parse(JSON.stringify(p.local.gates));
  } finally { p.dom.window.close(); }
  // Another chain with Deband, Deband alone, is tried and runs.
  const q = processingPage({site: {on: true, deband: 'quality'}, cost, gates});
  try {
    await flush();
    assert.deepEqual([...q.report().video.running], ['deband']);
    assert.equal(q.report().video.stages.deband, 'On');
  } finally { q.dom.window.close(); }
});

test("Keep my choices' late chain draws on through a new size", async () => {
  const p = processingPage({site: {on: true, restore: 'detail', gpuFit: 'keep'}, stages: ['restore'], cost: {restore: 40},
    slowCreate: 200});
  try {
    await flush(1000);
    for (let i = 0; i < 6; i++) await p.frame(i / 30);
    assert.equal(p.report().video.fit, 'Keep my choices · frames drop');
    const made = p.counts.created.length, before = p.counts.submits;
    p.state.rect = [800, 450];
    await p.event('resize');
    for (let i = 6; i < 10; i++) await p.frame(i / 30);
    assert.equal(p.counts.created.length, made, 'nothing made again');
    assert.ok(p.counts.submits >= before + 4, 'drawn at each frame');
    assert.equal(p.canvas().style.visibility, 'visible');
  } finally { p.dom.window.close(); }
});

test('Rescale says frames drop only while Double runs, as the players', async () => {
  const p = processingPage({site: {on: true, denoise: 'strong', double: 'on', gpuFit: 'keep'},
    stages: ['denoise', 'upscale', 'downscale'], double: true, size: [640, 360], rect: [960, 540],
    cost: {denoise: 24, double: 3, upscale: 1, downscale: 1}});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 60);
    const r = p.report().video;
    assert.deepEqual([...r.running], ['denoise', 'upscale']);
    assert.equal(r.fit, 'Keep my choices · frames drop');
    assert.equal(r.stages.double, 'On · Upscale');
  } finally { p.dom.window.close(); }
});

test("a step's chain is timed at the size drawn, the whole chain at the screen's first", async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality', sharpen: 'medium'},
    stages: ['deband', 'restore', 'sharpen'], screen: [1920, 1080, 1], cost: {restore: 30, 'restore-luma': 20, deband: 3, sharpen: 2}});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    await flush();
    assert.deepEqual([...p.report().video.running], ['restore-luma', 'deband', 'sharpen']);
    assert.deepEqual(p.counts.timed.map((n, i) => n.join('+') + '@' + p.counts.timeOptions[i].size.join('x')),
      ['restore+deband+sharpen@1920x1080', 'restore+deband+sharpen@640x360', 'restore-luma+deband+sharpen@640x360']);
  } finally { p.dom.window.close(); }
});

test('Compare original holds the processed decision until it ends', async () => {
  const p = processingPage({site: {on: true, restore: 'detail', deband: 'quality'},
    cost: {restore: 30, 'restore-luma': 20, deband: 3}});
  try {
    await flush();
    p.w.LuxAcrisProcessing.toggleCompare();
    for (let i = 0; i < 14; i++) await p.frame(i / 30);
    await flush();
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['restore+deband'], 'nothing timed or decided meanwhile');
    assert.equal(p.report().video.fit, 'Auto · held while Compare original is on');
    p.w.LuxAcrisProcessing.toggleCompare();
    await flush();
    assert.deepEqual([...p.report().video.running], ['restore-luma', 'deband']);
  } finally { p.dom.window.close(); }
});

test('a stage that cannot be made once is off with its own reason, and the others run as timed', async () => {
  const site = {on: true, restore: 'detail', deband: 'quality'}, cost = {restore: 10, deband: 3};
  const first = processingPage({site, cost});
  let gates;
  try { await flush(); gates = JSON.parse(JSON.stringify(first.local.gates)); } finally { first.dom.window.close(); }
  // Timed before, so the chain that runs is made untimed: Restore's own buffers run out of memory once.
  const p = processingPage({site, cost, gates});
  const create = p.w.LuxAcrisRestore.create;
  let once = true, failed = null;
  p.w.LuxAcrisRestore.create = async (...args) => {
    if (!once) return create(...args);
    once = false;
    p.raise('out-of-memory', 'out of memory');
    failed = await create(...args);
    failed.destroy = () => { failed.destroyed = true; };
    return failed;
  };
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 30);
    const r = p.report().video;
    assert.equal(failed.destroyed, true, 'the stage made in the scope that reported it is destroyed');
    assert.equal(r.stages.restore, 'Off · not enough GPU memory');
    assert.equal(r.stages.deband, 'On');
    assert.deepEqual([...r.running], ['deband']);
    assert.equal(r.fit, 'Auto', 'nothing given up for time');
    const entries = Object.entries(p.local.gates);
    assert.ok(entries.some(([k, e]) => k.endsWith('|restore:detail+deband:quality@640x360') && e.ms > 0),
      'the reading that passed is kept');
    assert.deepEqual(entries.filter(([k]) => k.includes('|failed@')).map(([k, e]) => [k.split('|').slice(-2).join('|'), e.fail]),
      [['restore:detail|failed@640x360', 'gpu-memory']]);
    assert.equal(p.scopes.length, 0);
  } finally { p.dom.window.close(); }
});

test('Keep my choices draws the chain as chosen and the rows say frames drop, as in the players', async () => {
  const site = {on: true, denoise: 'strong', double: 'on', gpuFit: 'keep'};
  const p = processingPage({site, stages: ['denoise', 'upscale', 'downscale'], double: true, size: [640, 360],
    rect: [1280, 720], cost: {denoise: 24, double: 3, upscale: 1, downscale: 1}});
  try {
    await flush();
    for (let i = 0; i < 5; i++) await p.frame(i / 60);
    let r = p.report().video;
    assert.deepEqual([...r.running], ['denoise', 'double']);
    assert.equal(r.stages.denoise, 'On');
    assert.equal(r.stages.double, 'On · Double (frames drop)');
    assert.equal(r.fit, 'Keep my choices · frames drop');
    // A choice changed with the interval known: the new chain is timed whole, and nothing lighter.
    await p.change({...site, brightness: 5});
    for (let i = 0; i < 5; i++) await p.frame(0.5 + i / 60);
    assert.deepEqual(p.counts.timed.map(n => n.join('+')), ['denoise+double', 'denoise+double']);
    assert.deepEqual([...p.report().video.running], ['denoise', 'double', 'levels']);
    assert.equal(p.report().video.fit, 'Keep my choices · frames drop');
    // Auto gives up Double first, then Noise reduction, which alone does not fit.
    await p.change({...site, gpuFit: 'auto'});
    for (let i = 0; i < 5; i++) await p.frame(1 + i / 60);
    r = p.report().video;
    assert.deepEqual([...r.running], ['double']);
    assert.equal(r.stages.denoise, 'Off · too slow on this GPU (25 ms per frame)');
    assert.equal(r.stages.double, 'On · Double');
    assert.equal(r.fit, 'Auto · 1 step down');
  } finally { p.dom.window.close(); }
});

test("a stage that cannot be made at the screen's size runs at the size drawn", async () => {
  const p = processingPage({site: {on: true, deband: 'quality', sharpen: 'medium'}, stages: ['deband', 'sharpen'],
    screen: [2560, 1440, 1.5]});
  const time = p.w.LuxAcrisChain.time;
  p.w.LuxAcrisChain.time = async (device, chain, format, options) => {
    if (options.size[0] === 3840) throw Object.assign(new Error('gpu-memory'), {reason: 'gpu-memory'});
    return time(device, chain, format, options);
  };
  try {
    await flush();
    assert.deepEqual(p.counts.timeOptions.map(o => [...o.size]), [[960, 540]], 'timed at the size drawn');
    assert.deepEqual([...p.report().video.running], ['deband', 'sharpen']);
    assert.deepEqual(Object.keys(p.local.gates).filter(k => k.includes('failed')).map(k => k.split('|').slice(-2).join('|')),
      ['deband:quality+sharpen:medium@3840x2160|failed']);
  } finally { p.dom.window.close(); }
});

test('a timing the clock cannot tell from no time reads as one step of the clock, never as none', async () => {
  const {C, device} = recordedChain();
  let stamps;
  const create = device.createBuffer;
  device.createQuerySet = () => ({destroy() {}});
  device.createBuffer = d => d.usage & 32 ? {mapAsync: async () => {}, getMappedRange: () => stamps.buffer, unmap() {},
    destroy() {}} : create(d);
  const chain = {width: 64, height: 36, encode() {}};
  const time = () => C.time(device, chain, 'bgra8unorm', {runs: 2, warm: 0, features: ['timestamp-query']});
  const q = 65536n;
  // A clock rounded to 65536 ns: each frame begins and ends within one of its steps.
  stamps = new BigInt64Array([1000n * q, 1000n * q, 1001n * q, 1001n * q]);
  assert.equal(await time(), 0.065536);
  // A frame the clock saw take a step: its time.
  stamps = new BigInt64Array([1000n * q, 1001n * q, 1002n * q, 1002n * q]);
  assert.equal(await time(), 0.065536);
  stamps = new BigInt64Array([1000n * q, 1003n * q, 1004n * q, 1004n * q]);
  assert.equal(await time(), 0.196608);
  // No step at all in the run: within the nanosecond the clock counts in.
  // Of the gaps between the readings (3 steps and 1 here), the smallest.
  stamps = new BigInt64Array([1000n * q, 1000n * q, 1003n * q, 1003n * q, 1004n * q, 1004n * q]);
  assert.equal(await C.time(device, chain, 'bgra8unorm', {runs: 3, warm: 0, features: ['timestamp-query']}), 0.065536);
  stamps = new BigInt64Array([q, q, q, q]);
  assert.equal(await time(), 1e-6);
});

test('the gate times a chain at the size asked for, the picture drawn at it', async () => {
  const {C, device, textures} = recordedChain();
  const seen = [];
  const chain = {width: 1920, height: 1080, outWidth: 3840, outHeight: 2160,
    encode: (e, source, kind, target, view) => seen.push([...view.size])};
  await C.time(device, chain, 'bgra8unorm', {runs: 2, warm: 1, size: [2560, 1440]});
  assert.deepEqual(textures.filter(t => t.format === 'bgra8unorm').map(t => t.size), [[2560, 1440]]);
  assert.deepEqual(seen, [[2560, 1440], [2560, 1440], [2560, 1440]]);
  seen.length = 0;
  await C.time(device, chain, 'bgra8unorm', {runs: 1, warm: 0});
  assert.deepEqual(textures.filter(t => t.format === 'bgra8unorm').at(-1).size, [3840, 2160]);
  assert.deepEqual(seen, [[3840, 2160]]);
});

// `allSites`: the user gave the extension access to every site in the browser (getAll then lists
// https://*/* instead of each site). `frames`: the tab's documents (tabDocument), the page first.
function processingChrome({sites = {}, granted = [], tabUrl = 'https://video.example/watch', tabTitle = '', incognito = false,
  allow = true,
  allSites = false, apis = [], frames = [], session = {}, answer = () => undefined} = {}) {
  const local = {sites};
  const log = [];
  // What the scripts listen to: storage's changes, access given and taken back, messages to the worker.
  const on = {changed: [], added: [], removed: [], message: []};
  const tell = (listeners, ...args) => { for (const fn of listeners) try { fn(...args); } catch {} };
  const copy = o => JSON.parse(JSON.stringify(o));
  let registered = [];
  // A script reaches the page (the toolbar click opens it to the extension) and the documents of a
  // site whose access is held.
  const own = url => { const u = new URL(url); return `${u.protocol}//${u.hostname}/*`; };
  const held = origin => allSites || granted.includes(own(origin));
  const reach = d => d === frames[0] || held(d.location.origin);
  const chrome = {
    storage: {local: {get: async k => {
      const out = {};
      for (const key of [].concat(k)) if (key in local) out[key] = copy(local[key]);
      return out;
    }, set: async o => {
      Object.assign(local, copy(o));
      tell(on.changed, Object.fromEntries(Object.entries(copy(o)).map(([k, v]) => [k, {newValue: v}])), 'local');
    }},
    session: {get: async () => ({...session}), set: async o => Object.assign(session, o),
      remove: async k => { for (const key of [].concat(k)) delete session[key]; }},
    onChanged: {addListener: fn => on.changed.push(fn)}},
    // Sites (origins) and API permissions (the optional cookies) apart, as the browser keeps them.
    permissions: {getAll: async () => ({origins: allSites ? ['https://*/*', 'http://*/*'] : [...granted],
      permissions: [...apis]}),
      contains: async query => query.permissions ? query.permissions.every(p => apis.includes(p))
        : allSites || query.origins.every(o => granted.includes(o)),
      remove: async query => {
        if (query.permissions) {
          log.push(['remove-permissions', query.permissions]);
          for (const p of query.permissions) if (apis.includes(p)) apis.splice(apis.indexOf(p), 1);
        } else {
          log.push(['remove', query.origins]);
          for (const o of query.origins) if (granted.includes(o)) granted.splice(granted.indexOf(o), 1);
        }
        tell(on.removed, query);
        return true;
      },
      request: query => {
        if (query.permissions) {
          log.push(['request-permissions', query.permissions]);
          if (allow) apis.push(...query.permissions);
        } else {
          log.push(['request', query.origins]);
          if (allow) granted.push(...query.origins);
        }
        if (allow) tell(on.added, query);
        return Promise.resolve(allow);
      },
      onAdded: {addListener: fn => on.added.push(fn)}, onRemoved: {addListener: fn => on.removed.push(fn)}},
    // A message goes to the service worker where one runs (processingWorker).
    runtime: {id: 'ext', onMessage: {addListener: fn => on.message.push(fn)}, sendMessage: async message => {
      log.push(['message', message.type, message.site]);
      // `answer`: the worker's reply to a message the test gives one (the menu's Output device)
      const given = answer(message);
      if (given !== undefined) return given;
      return on.message.length ? new Promise(resolve => on.message[0](message, {id: 'ext'}, resolve)) : {ok: true};
    }},
    scripting: {
      getRegisteredContentScripts: async () => registered.map(s => ({...s})),
      registerContentScripts: async s => {
        await null;
        if (registered.length) throw new Error(`Duplicate script ID '${s[0].id}'`);
        log.push(['register', s[0].matches]);
        registered = s;
      },
      updateContentScripts: async s => {
        await null;
        if (!registered.length) throw new Error(`Content script with ID '${s[0].id}' does not exist.`);
        log.push(['update', s[0].matches]);
        registered = s;
      },
      unregisterContentScripts: async () => { log.push(['unregister']); registered = []; },
      // The documents targeted (the page alone unless allFrames, then those reached): a function runs in
      // each, and the content script's files leave it running there.
      executeScript: async details => {
        log.push(['execute', details.files ? details.files.join() : 'func', details.target]);
        const {allFrames, documentIds} = details.target;
        const docs = frames.filter(documentIds ? d => documentIds.includes(d.documentId) : allFrames ? reach : d => d === frames[0]);
        if (details.files) {
          for (const d of docs) d.LuxAcrisProcessing ??= {report: () => null};
          return [];
        }
        return Promise.all(docs.map(async d => {
          const world = details.world === 'MAIN' ? {document: d.document, location: d.location, URL} : d;
          return {frameId: d.frameId ?? frames.indexOf(d), documentId: d.documentId,
            result: await vm.runInContext(`(${details.func})(...${JSON.stringify(details.args || [])})`, vm.createContext(world))};
        }));
      },
    },
    // The tab the popup is opened on (5); a query by address finds it where its site's pattern is asked.
    tabs: {query: async q => [{id: 5, url: tabUrl, title: tabTitle, incognito}]
      .filter(t => q.active || q.url?.includes(own(t.url)))},
  };
  return {chrome, local, session, log, on, registered: () => registered};
}

// A document of the tab: its site, its frames ([src, width, height]) and, where processing runs in
// it, its report.
function tabDocument(documentId, origin, {iframes = [], report = null, shot = undefined} = {}) {
  return {documentId, location: {origin}, URL,
    document: {querySelectorAll: selector => selector !== 'iframe' ? []
      : iframes.map(([src, width, height]) => ({src, getBoundingClientRect: () => ({width, height})}))},
    ...(report ? {LuxAcrisProcessing: {report: () => report, setCompare() {}, shot}} : {})};
}

test('the content script is registered for the sites that are on and still allowed', async () => {
  const c = processingChrome({sites: {'https://a.example': {on: true}, 'https://b.example': {on: true},
    'https://c.example': {on: false}}, granted: ['https://a.example/*']});
  const context = vm.createContext({chrome: c.chrome, URL});
  vm.runInContext(read('shared.js'), context);
  vm.runInContext(read('processing/sites.js'), context);
  const S = context.LuxAcrisSites;
  assert.deepEqual([...await S.sync()], ['https://a.example/*']);
  assert.deepEqual(Object.keys(c.local.sites), ['https://a.example'],
    'a removed permission turns the site off, and a site that is off is not kept');
  const script = c.registered()[0];
  assert.deepEqual([...script.matches], ['https://a.example/*']);
  assert.ok(script.excludeMatches.some(m => m.includes('youtube.com')));
  assert.ok(script.allFrames);
  for (const file of [...script.js, ...Object.values(S.STAGE_FILES)])
    assert.ok(fs.existsSync(`edge-extension/${file}`), file);
  assert.deepEqual([...script.js], ['processing/logic.js', 'processing/chain.js', 'processing/content.js'],
    'the stage scripts are not injected into every frame');
  await S.set('https://a.example', {on: false});
  await S.sync();
  assert.deepEqual(c.log.at(-1), ['unregister']);
  assert.deepEqual({...c.local.sites}, {});
  await S.set('https://d.example', {on: true, deband: 'quality'});
  await S.remove('https://d.example');
  await S.remove('https://e.example');
  assert.deepEqual({...c.local.sites}, {}, 'remove forgets the site and its settings');
  assert.equal(S.pattern('http://localhost:8080'), 'http://localhost/*');
});

test('a site stays on when the browser gives the extension access to all sites', async () => {
  const c = processingChrome({sites: {'https://a.example': {on: true}}, allSites: true});
  const context = vm.createContext({chrome: c.chrome, URL});
  vm.runInContext(read('shared.js'), context);
  vm.runInContext(read('processing/sites.js'), context);
  assert.deepEqual([...await context.LuxAcrisSites.sync()], ['https://a.example/*']);
  assert.equal(c.local.sites['https://a.example'].on, true);
});

function processingWorker(options) {
  const c = processingChrome(options);
  const chrome = {...c.chrome,
    runtime: {...c.chrome.runtime, onInstalled: {addListener() {}}, onStartup: {addListener() {}},
      // `native`: the browser connection's port (connectNative).
      ...(options?.native ? {connectNative: options.native} : {}),
      // `offscreenRead`: the offscreen document's answer to the worker's message (processing/offscreen.js).
      ...(options?.offscreenRead ? {sendMessage: async message => options.offscreenRead(message)} : {}),
      ...(options?.firefox ? {getURL: path => 'moz-extension://uuid/' + path} : {})},
    tabs: {...c.chrome.tabs, onRemoved: {addListener() {}}},
    alarms: {create: async () => {}, clear: async () => false, onAlarm: {addListener() {}}},
    // `offscreen`: the offscreen documents API (processing/read.js).
    ...(options?.offscreen ? {offscreen: options.offscreen} : {})};
  const context = vm.createContext({chrome, URL, setTimeout, clearTimeout, console, crypto: require('node:crypto')});
  runBackground(context, options?.firefox);
  const send = (message, sender) => new Promise(resolve => c.on.message[0](message, {id: 'ext', ...sender}, resolve));
  return {...c, send};
}

test('the service worker starts processing in open tabs of a site the user just allowed, once', async () => {
  const c = processingWorker({sites: {'https://a.example': {on: true}}, granted: ['https://a.example/*'],
    tabUrl: 'https://a.example/watch', frames: [tabDocument('doc-1', 'https://a.example')]});
  c.on.added[0]({origins: ['https://a.example/*']});
  await flush();
  assert.deepEqual(c.log.map(e => e[0]), ['register', 'execute', 'execute']);
  assert.equal(c.log[2][1], 'processing/logic.js,processing/chain.js,processing/content.js');
  assert.equal(c.log[2][2].tabId, 5, 'the tab at that address');
  // The popup's switch for the same site and tab: its document runs the script already.
  assert.equal((await c.send({type: 'processing-on', site: 'https://a.example', tabId: 5}, {})).ok, true);
  assert.equal(c.log.filter(e => e[0] === 'execute' && e[1] !== 'func').length, 1);
});

test('turning a site on keeps enabled records and starts fresh after turning it off', async () => {
  const site = 'https://a.example', on = {type: 'processing-on', site, tabId: 5};
  const fresh = {on: true, restore: 'auto', deband: 'auto', double: 'on', sharpen: 'auto'};
  const L = processingLogic();
  for (const saved of [{on: true}, {on: true, restore: 'off', deband: 'off', double: 'off', sharpen: 'off'},
    {on: true, deband: 'quality', sharpen: 'off', brightness: 6}]) {
    const c = processingWorker({sites: {[site]: saved}, allSites: true});
    await c.send(on, {});
    assert.deepEqual(c.local.sites[site], saved);
    assert.deepEqual([...L.wanted(L.settings(c.local.sites, site))], saved.brightness ? ['deband', 'levels'] : []);
    await c.send({type: 'processing-off', site}, {});
    assert.equal(c.local.sites[site], undefined);
    await c.send(on, {});
    assert.deepEqual(c.local.sites[site], fresh);
  }
});

test('turning a site on discards leftover choices of a site that was off', async () => {
  const site = 'https://a.example';
  for (const stale of [{sharpen: 'low'}, {on: false, restore: 'off', brightness: 6}]) {
    const c = processingWorker({sites: {[site]: stale}, allSites: true});
    await c.send({type: 'processing-on', site, tabId: 5}, {});
    assert.deepEqual(c.local.sites[site], {on: true, restore: 'auto', deband: 'auto', double: 'on', sharpen: 'auto'});
  }
});

test('the service worker registers before it starts a tab, and two contexts syncing at once both succeed', async () => {
  const c = processingWorker({sites: {'https://a.example': {on: true}}, granted: ['https://a.example/*'],
    frames: [tabDocument('doc-1', 'https://a.example')]});
  assert.equal((await c.send({type: 'processing-on', site: 'https://a.example', tabId: 7}, {})).ok, true);
  assert.deepEqual(c.log.map(e => e[0]), ['register', 'execute', 'execute']);
  // The popup's copy of sites.js and the worker's sync at the same time (a permission just added).
  const d = processingChrome({sites: {'https://a.example': {on: true}}, granted: ['https://a.example/*']});
  const contexts = [0, 1].map(() => vm.createContext({chrome: d.chrome, URL}));
  for (const context of contexts) { vm.runInContext(read('shared.js'), context); vm.runInContext(read('processing/sites.js'), context); }
  const results = await Promise.all(contexts.map(context => context.LuxAcrisSites.sync()));
  assert.deepEqual(results.map(r => [...r]), [['https://a.example/*'], ['https://a.example/*']]);
  assert.deepEqual(d.log.map(e => e[0]), ['register', 'update']);
});

test('the service worker injects a stage script into the asking frame of an allowed site only', async () => {
  const c = processingWorker({sites: {'https://a.example': {on: true}, 'https://b.example': {on: false},
    'https://d.example': {on: true}}, granted: ['https://a.example/*', 'https://b.example/*']});
  const frame = {tab: {id: 3}, frameId: 2, documentId: 'doc-2', url: 'https://a.example/watch'};
  assert.equal((await c.send({type: 'processing-stage', stage: 'double'}, frame)).ok, true);
  const run = c.log.find(e => e[0] === 'execute');
  assert.equal(run[1], 'processing/double.js');
  assert.equal(run[2].tabId, 3);
  assert.deepEqual([...run[2].documentIds], ['doc-2']);
  assert.equal(run[2].frameIds, undefined);
  for (const [message, sender] of [
    [{type: 'processing-stage', stage: 'double'}, {...frame, url: 'https://b.example/'}],
    [{type: 'processing-stage', stage: 'double'}, {...frame, url: 'https://c.example/'}],
    // On, but its access taken back in the browser.
    [{type: 'processing-stage', stage: 'double'}, {...frame, url: 'https://d.example/'}],
    [{type: 'processing-stage', stage: '../background'}, frame],
    [{type: 'processing-stage', stage: 'deband'}, {...frame, id: 'other'}],
    [{type: 'processing-stage', stage: 'deband'}, {...frame, documentId: undefined}],
  ]) assert.equal((await c.send(message, sender)).ok, false, JSON.stringify([message, sender]));
  assert.equal(c.log.filter(e => e[0] === 'execute').length, 1);
});

test('a processed page asks the browser connection for Windows\' caption style, from an allowed site only', async () => {
  const asked = [];
  // The host answers the request itself (native_host, captionStyle).
  let answer = null;
  const native = () => ({onMessage: {addListener(fn) { answer = fn; }}, onDisconnect: {addListener() {}},
    disconnect() { asked.push('closed'); },
    postMessage(message) {
      asked.push(message.action);
      queueMicrotask(() => answer({ok: true, values: {fontStyle: 4}, requestId: message.requestId}));
    }});
  const c = processingWorker({sites: {'https://a.example': {on: true}, 'https://b.example': {on: false}},
    granted: ['https://a.example/*', 'https://b.example/*'], native});
  const frame = {tab: {id: 3}, frameId: 2, documentId: 'doc-2', url: 'https://a.example/watch'};
  const reply = await c.send({type: 'processing-captions'}, frame);
  assert.deepEqual([reply.ok, {...reply.values}], [true, {fontStyle: 4}]);
  assert.deepEqual(asked, ['captionStyle', 'closed'], 'asked once; a connection opened for it alone closes after it');
  for (const sender of [{...frame, url: 'https://b.example/'}, {...frame, url: 'https://c.example/'}, {...frame, tab: undefined}])
    assert.deepEqual({...await c.send({type: 'processing-captions'}, sender)}, {ok: false}, JSON.stringify(sender));
  assert.equal(asked.length, 2, 'nothing asked for a site that is off or for no tab');
  // Kept for the browser session: another page's ask is answered from memory, with no request.
  const again = await c.send({type: 'processing-captions'}, {...frame, tab: {id: 4}});
  assert.deepEqual([again.ok, {...again.values}], [true, {fontStyle: 4}]);
  assert.equal(asked.length, 2);
  assert.deepEqual({...c.session.captionStyle.values}, {fontStyle: 4}, 'in the session\'s storage, in memory');
});

test('the worker reads another site\'s sheet for a processed page from its offscreen document, opened once, for an allowed site only',
  async () => {
  const log = [];
  const offscreen = {hasDocument: async () => log.some(entry => entry[0] === 'open'),
    createDocument: async options => { log.push(['open', options.url, [...options.reasons]]); }};
  const c = processingWorker({sites: {'https://a.example': {on: true}, 'https://b.example': {on: false}},
    granted: ['https://a.example/*', 'https://b.example/*'], offscreen, offscreenRead: async message => {
      log.push(['read', message.type, message.url]);
      return {ok: true, type: 'text/css', data: 'YQ=='};
    }});
  const frame = {tab: {id: 3}, frameId: 0, documentId: 'doc', url: 'https://a.example/watch'};
  assert.deepEqual({...await c.send({type: 'processing-read', url: 'https://cdn.example/a.css'}, frame)},
    {ok: true, type: 'text/css', data: 'YQ=='});
  await c.send({type: 'processing-read', url: 'https://cdn.example/b.css'}, frame);
  assert.deepEqual(log, [['open', 'processing/offscreen.html', ['IFRAME_SCRIPTING']],
    ['read', 'processing-offscreen-read', 'https://cdn.example/a.css'], ['read', 'processing-offscreen-read', 'https://cdn.example/b.css']]);
  // A site that is off, no tab, an address that is no site's: nothing read.
  for (const [sender, url] of [[{...frame, url: 'https://b.example/'}, 'https://cdn.example/a.css'],
    [{...frame, tab: undefined}, 'https://cdn.example/a.css'], [frame, 'file:///C:/a.css'], [frame, 'data:text/css,a{}']])
    assert.equal(await c.send({type: 'processing-read', url}, sender), null, JSON.stringify([sender.url, url]));
  assert.equal(log.length, 3);
});

test('the caption style\'s reading: one request at a time, asked again only after no answer, the host\'s own answer kept, renewed once a worker run',
  async () => {
  const frame = {tab: {id: 3}, frameId: 0, documentId: 'doc', url: 'https://a.example/watch'};
  const site = {sites: {'https://a.example': {on: true}}, granted: ['https://a.example/*']};
  // `answers`: what each request gets: a reading, the host's own "none on this PC", or no answer (the connection closes).
  const host = answers => {
    const asked = [];
    let listen = null, closed = null;
    const native = () => ({onMessage: {addListener(fn) { listen = fn; }}, onDisconnect: {addListener(fn) { closed = fn; }},
      disconnect() {}, postMessage(message) {
        const kind = answers[asked.push(message.action) - 1];
        queueMicrotask(() => kind === 'gone' ? closed({error: {message: 'gone'}})
          : listen(kind === 'none' ? {ok: false, requestId: message.requestId} : {ok: true, values: {fontStyle: 4}, requestId: message.requestId}));
      }});
    return {asked, native};
  };
  const ask = c => c.send({type: 'processing-captions'}, frame).then(r => r.ok);
  // Two pages at once: one request.
  let h = host(['read']), c = processingWorker({...site, native: h.native});
  assert.deepEqual(await Promise.all([ask(c), ask(c)]), [true, true]);
  assert.equal(h.asked.length, 1);
  // No answer (no connection): nothing kept, asked again at the next ask, which reads it.
  h = host(['gone', 'read']);
  c = processingWorker({...site, native: h.native});
  assert.equal(await ask(c), false);
  assert.equal(c.session.captionStyle, undefined);
  assert.equal(await ask(c), true);
  assert.equal(h.asked.length, 2);
  // The host's own "none on this PC" is kept: not asked again.
  h = host(['none', 'read']);
  c = processingWorker({...site, native: h.native});
  assert.equal(await ask(c), false);
  assert.equal(await ask(c), false);
  assert.equal(h.asked.length, 1);
  // A worker started again with a reading kept: answered from it at once, renewed in the background once.
  h = host(['read', 'read']);
  c = processingWorker({...site, native: h.native, session: {captionStyle: {values: {fontStyle: 1}}}});
  assert.equal(await ask(c), true);
  await flush();
  assert.deepEqual({...c.session.captionStyle.values}, {fontStyle: 4});
  assert.equal(await ask(c), true);
  await flush();
  assert.equal(h.asked.length, 1);
});

test('the switch turns a site on in the worker once its access is held, and starts only its documents, once', async () => {
  // The page's own site is off (the toolbar click lets the extension reach it), the player's site is
  // turned on there, and an ad's site is allowed in the browser but off.
  const granted = ['https://ads.example/*'];
  const docs = [tabDocument('page', 'https://video.example'), tabDocument('player', 'https://player.example'),
    tabDocument('ad', 'https://ads.example')];
  const c = processingWorker({granted, frames: docs});
  const started = () => docs.filter(d => d.LuxAcrisProcessing).map(d => d.documentId);
  // Asked for, not given yet: nothing is saved or started; a grant of another site leaves it waiting.
  await c.send({type: 'processing-on', site: 'https://player.example', tabId: 5}, {});
  assert.deepEqual({...c.local.sites}, {});
  assert.deepEqual(started(), []);
  granted.push('https://other.example/*');
  c.on.added[0]({origins: ['https://other.example/*']});
  await flush();
  assert.deepEqual({...c.local.sites}, {});
  // Its grant: saved on, and its documents started in the click's tab.
  granted.push('https://player.example/*');
  c.on.added[0]({origins: ['https://player.example/*']});
  await flush();
  assert.equal(c.local.sites['https://player.example'].on, true);
  assert.deepEqual(started(), ['player']);
  // Its access taken back in the browser, then given again there: that grant is not the click's.
  await c.chrome.permissions.remove({origins: ['https://player.example/*']});
  await flush();
  granted.push('https://player.example/*');
  c.on.added[0]({origins: ['https://player.example/*']});
  await flush();
  assert.equal('https://player.example' in c.local.sites, false);
  // The page's own site turned on a moment later, its access held already: its document starts too.
  granted.push('https://video.example/*');
  await c.send({type: 'processing-on', site: 'https://video.example', tabId: 5}, {});
  assert.deepEqual(started(), ['page', 'player']);
  assert.equal(c.log.filter(e => e[1] === 'processing/logic.js,processing/chain.js,processing/content.js').length, 2);
});

test('the worker changes one site at a time, and an Off does not wait for a tab that is slow to start', async () => {
  const a = 'https://a.example', b = 'https://b.example';
  // On of one site and Off of another at the same moment, storage slow to answer what it read: both
  // hold (the site turned off keeps its access: another port of its host is on).
  const c = processingWorker({sites: {'http://b.example:8080': {on: true}, 'http://b.example:3000': {on: true}},
    granted: [`${a}/*`, 'http://b.example/*']});
  const get = c.chrome.storage.local.get;
  c.chrome.storage.local.get = async k => { const read = await get(k); await new Promise(r => setTimeout(r, 5)); return read; };
  await Promise.all([c.send({type: 'processing-on', site: a, tabId: 5}, {}),
    c.send({type: 'processing-off', site: 'http://b.example:8080'}, {})]);
  assert.deepEqual(Object.keys(c.local.sites).sort(), ['http://b.example:3000', a]);
  // A tab whose documents do not answer (still loading): an Off meanwhile is answered and done.
  const d = processingWorker({sites: {[b]: {on: true}}, granted: [`${a}/*`, `${b}/*`],
    frames: [tabDocument('doc-1', a)]});
  d.chrome.scripting.executeScript = () => new Promise(() => {});
  d.send({type: 'processing-on', site: a, tabId: 5}, {});
  await flush();
  const off = d.send({type: 'processing-off', site: b}, {}).then(() => 'answered');
  assert.equal(await Promise.race([off, new Promise(r => setTimeout(() => r('waiting'), 200))]), 'answered');
  assert.equal(b in d.local.sites, false);
  assert.ok(d.log.some(e => e[0] === 'remove' && e[1].includes(`${b}/*`)), 'its access given back');
});

// `c`: the browser of a popup opened earlier (its worker, storage and access), for a popup opened again.
function processingPopup(options, c = options?.worker ? processingWorker(options) : processingChrome(options)) {
  const scheme = options?.firefox ? 'moz-extension' : 'chrome-extension';
  const dom = new JSDOM(read('popup.html'), {url: `${scheme}://id/popup.html`, runScripts: 'outside-only'});
  const loaded = options?.loaded ?? '1.0.1', folder = options && 'folder' in options ? options.folder : loaded;
  dom.window.chrome = {...c.chrome, runtime: {...c.chrome.runtime, getURL: path => `${scheme}://id/${path}`,
    getManifest: () => ({version: loaded})}};
  dom.window.fetch = async url => {
    if (url !== `${scheme}://id/manifest.json` || folder === null) throw new TypeError('Failed to fetch');
    return {json: async () => ({version: folder})};
  };
  // jsdom runs outside scripts explicitly, including the popup's local picture modules.
  const head = dom.window.document.head;
  const append = head.appendChild.bind(head);
  head.appendChild = script => {
    append(script);
    if (script.src) {
      dom.window.eval(read(new URL(script.src).pathname.slice(1)));
      script.onload();
    }
    return script;
  };
  for (const script of dom.window.document.querySelectorAll('script[src]')) dom.window.eval(read(script.getAttribute('src')));
  return {...c, dom, $: id => dom.window.document.getElementById(id)};
}

// The popup on a page whose video may play in a frame of another site (an embedded player).
const pick = (p, site) => { p.$('sites').value = site; p.$('sites').dispatchEvent(new p.dom.window.Event('change')); };
const playing = (width, height) => ({video: {width, height, fps: 24, status: null, stages: {}}});

test("the Fit to this GPU row offers the players' Auto and Keep my choices for the site and says what the page does", async () => {
  const top = 'https://video.example';
  const report = {video: {...playing(1920, 1080).video, stages: {denoise: 'On'}, fit: 'Keep my choices · frames drop'}};
  const p = processingPopup({tabUrl: top, sites: {[top]: {on: true, denoise: 'strong'}}, granted: [top + '/*'],
    frames: [tabDocument('page', top, {report})]});
  try {
    await flush();
    assert.equal(p.$('gpuFit').labels[0].textContent, 'Fit to this GPU');
    assert.deepEqual([...p.$('gpuFit').options].map(o => [o.value, o.textContent]), [['auto', 'Auto'], ['keep', 'Keep my choices']]);
    assert.equal(p.$('gpuFit').value, 'auto', "the players' default");
    assert.equal(p.$('gpuFit-state').textContent, 'Keep my choices · frames drop');
    p.$('gpuFit').value = 'keep';
    p.$('gpuFit').dispatchEvent(new p.dom.window.Event('change'));
    await flush();
    assert.deepEqual(p.local.sites[top], {on: true, denoise: 'strong', gpuFit: 'keep'});
    assert.equal(p.$('gpuFit').value, 'keep');
  } finally { p.dom.window.close(); }
  // A site kept at Keep my choices shows it.
  const q = processingPopup({tabUrl: top, sites: {[top]: {on: true, gpuFit: 'keep'}}, granted: [top + '/*'],
    frames: [tabDocument('page', top, {report})]});
  try {
    await flush();
    assert.equal(q.$('gpuFit').value, 'keep');
  } finally { q.dom.window.close(); }
});

test("the popup shows Playback info and hands the players' shots of the picture shown to the browser's downloads",
  async () => {
  const live = processingPage({site: {on: true, deband: 'quality'}, rect: [640, 360]});
  const top = live.origin;
  await flush();
  for (let i = 0; i < 5; i++) await live.frame(i / 25);
  live.video.currentTime = 83.4567;
  live.w.document.title = 'A film: part 1';
  const docs = [tabDocument('page', top)];
  docs[0].LuxAcrisProcessing = live.w.LuxAcrisProcessing;
  // The tab's title as the popup opened: the files are named after the document shot, as it is when shot.
  const p = processingPopup({tabUrl: top + '/watch', tabTitle: 'Another film', sites: {[top]: {on: true, deband: 'quality'}},
    granted: [top + '/*'], frames: docs});
  const downloads = [];
  const blobs = new Map();
  p.dom.window.URL.createObjectURL = blob => { const url = `blob:${blobs.size}`; blobs.set(url, blob); return url; };
  p.dom.window.HTMLAnchorElement.prototype.click = function () { downloads.push([this.download, this.href]); };
  const files = from => Promise.all(downloads.slice(from).map(async ([, url]) =>
    record(new Uint8Array(await blobs.get(url).arrayBuffer()))[3]));
  const poll = async () => { await new Promise(r => setTimeout(r, 1100)); await flush(); };
  try {
    await flush();
    assert.equal(p.$('info-title').hidden, false);
    assert.equal(p.$('info').hidden, false);
    assert.equal(p.dom.window.getComputedStyle(p.$('info')).whiteSpace, 'pre-line', 'a line each');
    assert.equal(p.$('info').textContent, ['Input: 1920×1080 · 25 fps · 8-bit 4:2:0',
      'Fit to this GPU: Auto · 3.5 of 40.0 ms per frame at 25 fps', 'Output: SDR · 16-bit float',
      'Renderer: WebGPU · test fake'].join('\n'));
    assert.equal(p.$('shot').textContent, 'Screenshot without subtitles');
    assert.equal(p.$('pair').textContent, 'Screenshots original and processed');
    assert.equal(p.$('shot').disabled, false);
    assert.equal(p.$('shot-state').hidden, true);
    p.$('pair').click();
    await flush();
    assert.deepEqual(downloads.map(d => d[0]), ['A film part 1 0-01-23.457 original.png',
      'A film part 1 0-01-23.457 processed.png']);
    assert.deepEqual(await files(0), [['frame'], ['canvas']]);
    assert.ok(downloads.every(([, url]) => blobs.get(url).type === 'image/png'));
    assert.equal(p.$('shot-state').textContent,
      "Screenshots handed to the browser's downloads · A film part 1 0-01-23.457 original and processed");
    assert.equal(p.$('shot-state').hidden, false);
    const run = p.log.filter(e => e[0] === 'execute' && e[1] === 'func').at(-1);
    assert.deepEqual([...run[2].documentIds], ['page']);
    const pictures = live.counts.pictures.length;
    p.$('shot').click();
    await flush();
    assert.deepEqual(downloads.slice(2).map(d => d[0]), ['A film part 1 0-01-23.457.png']);
    assert.deepEqual(await files(2), [['canvas']]);
    assert.equal(live.counts.pictures.length, pictures + 2, 'the processed picture alone');
    assert.equal(p.$('shot-state').textContent,
      "Screenshot handed to the browser's downloads · A film part 1 0-01-23.457.png");
    // Under Compare original: the page's own picture, and the players' line in Fit's place.
    live.w.LuxAcrisProcessing.setCompare(true);
    await poll();
    assert.equal(p.$('shot').disabled, false);
    assert.equal(p.$('info').textContent, ['Input: 1920×1080 · 25 fps · 8-bit 4:2:0',
      'Compare: original picture, effects off', 'Output: SDR · 16-bit float', 'Renderer: WebGPU · test fake'].join('\n'));
    p.$('shot').click();
    await flush();
    assert.deepEqual(downloads.slice(3).map(d => d[0]), ['A film part 1 0-01-23.457.png']);
    assert.deepEqual(await files(3), [['frame']]);
    live.w.LuxAcrisProcessing.setCompare(false);
    // A shot the page refuses: its reason, and nothing handed over.
    live.video.controls = true;
    await live.frame(0.4);
    p.$('pair').click();
    await flush();
    assert.equal(downloads.length, 4);
    assert.equal(p.$('shot-state').textContent,
      "Screenshot pair failed (both) · the browser's own video controls would be covered");
    // The next poll reads that no processed picture is shown: greyed, and no line of a processed output.
    await poll();
    assert.equal(p.$('shot').disabled, true);
    assert.equal(p.$('pair').disabled, true);
    assert.equal(p.$('info').textContent, 'Input: 1920×1080 · 25 fps · 8-bit 4:2:0');
  } finally { p.dom.window.close(); live.dom.window.close(); }
});

test('a shot the page does not answer says it failed', async () => {
  const top = 'https://video.example';
  const report = {adapter: null, canvas: null, video: {...playing(1280, 720).video, stages: {deband: 'On'}, shown: 'processed'}};
  const p = processingPopup({tabUrl: top, sites: {[top]: {on: true, deband: 'quality'}}, granted: [top + '/*'],
    frames: [tabDocument('page', top, {report})]});
  try {
    await flush();
    assert.equal(p.$('pair').disabled, false);
    p.$('pair').click();
    await flush();
    assert.equal(p.$('shot-state').textContent, 'Screenshot pair failed (both) · no processed picture now');
  } finally { p.dom.window.close(); }
});

test('the shots are off in a private window and say why, Playback info stays', async () => {
  const top = 'https://video.example';
  const report = {adapter: 'amd rdna-4', canvas: 'bgra8unorm',
    video: {...playing(1280, 720).video, stages: {deband: 'On'}, fit: 'Auto', shown: 'processed', format: 'I420'}};
  const options = {tabUrl: top, incognito: true, sites: {[top]: {on: true, deband: 'quality'}}, granted: [top + '/*'],
    frames: [tabDocument('page', top, {report, shot: () => { throw new Error('no shot here'); }})]};
  const p = processingPopup(options);
  try {
    await flush();
    assert.equal(p.$('shot').disabled, true);
    assert.equal(p.$('pair').disabled, true);
    assert.equal(p.$('shot-state').textContent,
      'Off in incognito windows: the browser would list the files among the downloads of its normal windows.');
    assert.equal(p.$('shot-state').hidden, false);
    assert.equal(p.$('info').textContent, ['Input: 1280×720 · 8-bit 4:2:0', 'Fit to this GPU: Auto',
      'Output: SDR · 8-bit', 'Renderer: WebGPU · amd rdna-4'].join('\n'));
  } finally { p.dom.window.close(); }
  // Edge names its private windows.
  const e = processingPopup(options);
  Object.defineProperty(e.dom.window.navigator, 'userAgent', {configurable: true,
    value: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36 Edg/150.0'});
  try {
    await flush();
    assert.equal(e.$('shot-state').textContent,
      'Off in InPrivate windows: the browser would list the files among the downloads of its normal windows.');
  } finally { e.dom.window.close(); }
  // A site whose video is not processed: greyed, with no note of its own (the status says why), no info lines.
  const q = processingPopup({tabUrl: top, sites: {[top]: {on: true, deband: 'quality'}}, granted: [top + '/*'],
    frames: [tabDocument('page', top, {report: {adapter: null, canvas: null, video: {...playing(0, 0).video,
      status: 'Off · protected video', stages: {deband: 'Off · protected video'}, fit: null, shown: null}}})]});
  try {
    await flush();
    assert.equal(q.$('shot').disabled, true);
    assert.equal(q.$('shot-state').hidden, true);
    assert.equal(q.$('info').hidden, true);
    assert.equal(q.$('info-title').hidden, true);
    assert.equal(q.$('status').textContent, 'Off · protected video');
  } finally { q.dom.window.close(); }
});

test('the Compare original popup offers a processed frame and keeps the return click with its picture', async () => {
  const live = processingPage(), larger = processingPage();
  const top = 'https://page.example', embed = live.origin;
  const docs = [tabDocument('page', top, {report: playing(4096, 2160)}), tabDocument('video', embed),
    tabDocument('covered', embed, {report: {video: {...playing(4096, 2160).video, status: 'Off · protected video'}}})];
  docs[1].LuxAcrisProcessing = live.w.LuxAcrisProcessing;
  larger.setSize([3840, 2160]);
  const options = {tabUrl: top, sites: {[top]: {on: true}, [embed]: {on: true, deband: 'quality'}},
    granted: [embed + '/*'], frames: docs};
  await flush();
  const p = processingPopup(options);
  try {
    await flush();
    assert.equal(p.$('sites').value, embed, 'the available picture supplies the default site');
    pick(p, top);
    assert.equal(p.$('compare').disabled, true, 'the chosen site has no processed picture');
    pick(p, embed);
    assert.equal(p.$('compare').disabled, false);
    assert.match(p.$('compare').labels[0].textContent, /Compare original \(B\)/);
    assert.equal(JSON.parse(read('manifest.json')).commands?.['compare-original'], undefined);
    p.$('compare').click();
    await flush();
    assert.equal(live.canvas().style.visibility, 'hidden');
    assert.equal(p.$('deband-state').textContent, 'Held while Compare original is on');
    assert.equal(p.$('deband').value, 'quality');
    const joined = tabDocument('joined', embed);
    joined.LuxAcrisProcessing = larger.w.LuxAcrisProcessing;
    docs.push(joined);
    const reopened = processingPopup(options, p);
    try {
      await flush();
      assert.equal(reopened.$('compare').getAttribute('aria-checked'), 'true');
      reopened.$('compare').click();
      await flush();
      assert.equal(live.canvas().style.visibility, 'visible');
      assert.equal(larger.report().video.compare, false);
      assert.equal(reopened.$('deband-state').textContent, 'On');
      assert.equal(reopened.$('power').getAttribute('aria-checked'), 'true');
      assert.deepEqual(p.local.sites, options.sites);
      assert.deepEqual(options.granted, [embed + '/*']);
    } finally { reopened.dom.window.close(); }
  } finally { p.dom.window.close(); live.dom.window.close(); larger.dom.window.close(); }
});

test('a picture choice ends Compare original only for the selected site in this tab, even between videos', async () => {
  const active = processingPage(), between = processingPage(), otherTab = processingPage();
  const origin = active.origin, top = 'https://page.example';
  const docs = [tabDocument('top', top), tabDocument('video', origin), tabDocument('between', origin)];
  const otherSite = processingPage({origin: top});
  for (const [i, p] of [otherSite, active, between].entries()) docs[i].LuxAcrisProcessing = p.w.LuxAcrisProcessing;
  const c = processingChrome({tabUrl: top, granted: [origin + '/*'], frames: docs,
    sites: {[origin]: {on: true, deband: 'quality'}, [top]: {on: true, deband: 'quality'}}});
  c.on.changed.push((changes, area) => {
    if (area === 'local' && changes.sites)
      for (const p of [active, between, otherTab, otherSite]) p.changeSites(changes.sites.newValue);
  });
  const popup = processingPopup({}, c);
  try {
    await flush();
    for (const p of [active, between, otherTab, otherSite]) p.w.LuxAcrisProcessing.toggleCompare();
    const host = between.video.parentElement;
    between.video.remove();
    between.w.document.dispatchEvent(new between.w.Event('play'));
    assert.equal(between.report().video, null);
    pick(popup, origin);
    popup.$('deband').value = 'compressed';
    popup.$('deband').dispatchEvent(new popup.dom.window.Event('change'));
    await flush();
    host.append(between.video);
    await between.event('loadedmetadata');
    for (const p of [active, between, otherTab]) assert.equal(p.local.sites[origin].deband, 'compressed');
    assert.deepEqual([active, between, otherTab, otherSite].map(p => p.report().video.compare),
      [false, false, true, true]);
    assert.deepEqual([active, between, otherTab, otherSite].map(p => p.canvas().style.visibility),
      ['visible', 'visible', 'hidden', 'hidden']);
  } finally { popup.dom.window.close(); for (const p of [active, between, otherTab, otherSite]) p.dom.window.close(); }
});

test('Compare original enters the first equal-sized frame and returns every comparing frame on its site', async () => {
  const first = processingPage(), second = processingPage(), site = first.origin;
  const docs = [tabDocument('later', site), tabDocument('earlier', site)];
  for (const [i, p] of [second, first].entries()) {
    docs[i].frameId = 2 - i;
    docs[i].LuxAcrisProcessing = p.w.LuxAcrisProcessing;
  }
  await flush();
  const popup = processingPopup({tabUrl: site, sites: {[site]: {on: true, deband: 'quality'}}, frames: docs,
    granted: [site + '/*']});
  try {
    await flush();
    popup.$('compare').click();
    await flush();
    assert.deepEqual([first, second].map(p => p.report().video.compare), [true, false]);
    second.w.LuxAcrisProcessing.toggleCompare();
    popup.$('compare').click();
    await flush();
    assert.deepEqual([first, second].map(p => p.report().video.compare), [false, false]);
    assert.equal(popup.$('compare').getAttribute('aria-checked'), 'false');
    assert.equal(popup.$('deband-state').textContent, 'On');
  } finally { popup.dom.window.close(); first.dom.window.close(); second.dom.window.close(); }
});

test("the popup lists the other sites of the tab's frames, the largest first, and chooses none of them", async () => {
  const docs = [tabDocument('page', 'https://video.example', {iframes: [
    ['https://ads.example/slot', 970, 250],              // a billboard ad, larger than the player
    ['https://player.example/embed/1', 640, 360],
    ['https://cdn.example/f', 400, 300],
    ['https://tiny.example/x', 300, 50],                 // too small for a video
    ['https://www.youtube.com/embed/x', 1920, 1080],     // never: YouTube plays in the desktop player
    ['https://video.example/other', 1920, 1080],         // the page's own site
    ['about:blank', 1920, 1080], ['', 1920, 1080]]}),
    // A frame whose site's access is held shows a frame larger than any of the page's.
    tabDocument('cdn', 'https://cdn.example', {iframes: [['https://deep.example/v', 1280, 720]]}),
    // Documents reached that no frame names by its address: one that went on to another site, and
    // YouTube's (its access comes with the extension).
    tabDocument('moved', 'https://moved.example'), tabDocument('yt', 'https://www.youtube.com')];
  const p = processingPopup({worker: true, granted: ['https://cdn.example/*', 'https://moved.example/*',
    'https://www.youtube.com/*'], frames: docs});
  try {
    await flush();
    assert.deepEqual([...p.$('sites').options].map(o => [o.value, o.textContent]), [
      ['https://video.example', 'video.example · this page'], ['https://deep.example', 'deep.example · embedded'],
      ['https://ads.example', 'ads.example · embedded'], ['https://player.example', 'player.example · embedded'],
      ['https://cdn.example', 'cdn.example · embedded'], ['https://moved.example', 'moved.example · embedded']]);
    assert.equal(p.$('sites').value, 'https://video.example', "the page's own site, until the person chooses");
    assert.equal(p.$('sites').hidden, false);
    assert.equal(p.$('sites-note').hidden, false);
    assert.equal(p.$('host').hidden, true);
    assert.equal(p.$('status').textContent, 'Off');
    assert.equal(p.log.some(e => e[0] === 'request'), false);
  } finally { p.dom.window.close(); }
});

test("first use with an embedded player: its site picked, turned on and allowed; the rows change its video", async () => {
  const page = 'https://video.example', player = 'https://player.example';
  const iframes = [['https://player.example/embed/1', 640, 360]];
  const docs = [tabDocument('page', page, {iframes}), tabDocument('player', player)];
  const p = processingPopup({worker: true, frames: docs});
  try {
    await flush();
    pick(p, player);
    assert.equal(p.$('power').getAttribute('aria-checked'), 'false');
    assert.equal(p.$('status').textContent, 'Off');
    const before = p.log.length;
    p.$('power').click();
    assert.equal(p.log[before][0], 'request', 'asked first, inside the click');
    assert.deepEqual([...p.log[before][1]], ['https://player.example/*'], "the player's site alone");
    await flush();
    assert.equal(p.local.sites[player].on, true);
    assert.equal(page in p.local.sites, false, "the page's site stays off");
    assert.equal(p.$('power').getAttribute('aria-checked'), 'true');
    assert.equal(p.$('controls').hidden, false);
    assert.ok(docs[1].LuxAcrisProcessing, "processing runs in the player's document");
    assert.equal(docs[0].LuxAcrisProcessing, undefined, 'and not in the page');
    assert.deepEqual(p.log.filter(e => e[0] === 'execute' && e[1] !== 'func').map(e => e[2].tabId), [5],
      'started once, in the tab the click was made in');
    docs[1].LuxAcrisProcessing.report = () => playing(1280, 720);
    const option = p.$('sites').options[1];
    p.$('saturation').value = '150';
    p.$('saturation').dispatchEvent(new p.dom.window.Event('change'));
    await flush();
    assert.equal(p.local.sites[player].saturation, 150, "the row changes the player's site");
    assert.equal(p.$('status').textContent, '1280×720 · 24 fps · nothing chosen');
    assert.equal(p.$('sites').options[1], option, 'the same sites: the list is not made again (an open list stays open)');
    // Another frame comes: the list is made again, the player's site still in view.
    iframes.push(['https://more.example/x', 1280, 720]);
    p.$('retime').click();
    await flush();
    assert.deepEqual([...p.$('sites').options].map(o => o.value), [page, 'https://more.example', player]);
    assert.equal(p.$('sites').value, player);
    // Turned off: the player's site is forgotten and its access given back, the page's untouched.
    p.$('power').click();
    await flush();
    assert.equal(player in p.local.sites, false);
    assert.deepEqual(p.log.filter(e => e[0] === 'remove').map(e => [...e[1]]), [['https://player.example/*']]);
    assert.equal(p.$('power').getAttribute('aria-checked'), 'false');
    assert.equal(p.$('controls').hidden, true);
  } finally { p.dom.window.close(); }
});

test("until the person chooses, the popup shows the site of the largest video it sees, else the page's", async () => {
  const page = 'https://video.example', player = 'https://player.example';
  const frame = [['https://player.example/embed/1', 1280, 720]];
  for (const [label, docs, site, sites, size] of [
    ['a video in the page and one in a frame', [tabDocument('page', page, {iframes: frame, report: playing(1920, 1080)}),
      tabDocument('player', player, {report: playing(640, 360)})], page, [page, player], '1920×1080'],
    ["the frame's the larger", [tabDocument('page', page, {iframes: frame, report: playing(640, 360)}),
      tabDocument('player', player, {report: playing(1920, 1080)})], player, [page, player], '1920×1080'],
    ['a small video in the page beside a large frame whose video is not seen', [
      tabDocument('page', page, {iframes: frame, report: playing(400, 225)}), tabDocument('player', player)], page,
      [page, player], '400×225'],
    ["the frame's video, none in the page", [tabDocument('page', page, {iframes: frame}),
      tabDocument('player', player, {report: playing(640, 360)})], player, [page, player], '640×360'],
    ['the page alone', [tabDocument('page', page, {report: playing(640, 360)})], page, [page], '640×360'],
    // Inside a frame whose site's access is not held: known by their own reports alone.
    ['frames inside a frame the popup cannot reach', [tabDocument('page', page, {iframes: [['https://mid.example/', 1280, 720]]}),
      tabDocument('player', player, {report: playing(640, 360)}),
      tabDocument('other', 'https://other.example', {report: {video: null}})], player,
      [page, 'https://mid.example', player, 'https://other.example'], '640×360'],
  ]) {
    const p = processingPopup({sites: {[page]: {on: true}, [player]: {on: true}},
      granted: [`${page}/*`, `${player}/*`, 'https://other.example/*'], frames: docs});
    try {
      await flush();
      assert.equal(p.$('sites').value, site, label);
      assert.deepEqual([...p.$('sites').options].map(o => o.value), sites, label);
      assert.equal(p.$('sites').hidden, sites.length < 2, label);
      assert.equal(p.$('sites-note').hidden, sites.length < 2, label);
      assert.equal(p.$('host').hidden, sites.length > 1, label);
      assert.equal(p.$('status').textContent, `${size} · 24 fps · nothing chosen`, label);
    } finally { p.dom.window.close(); }
  }
});

test('the site the person chose stays the view: a click acts on it while a poll is slow, and its status is its own', async () => {
  const page = 'https://video.example', player = 'https://player.example';
  const iframes = [['https://player.example/embed/1', 1280, 720]];
  const docs = [tabDocument('page', page, {iframes}), tabDocument('player', player, {report: playing(1280, 720)})];
  const p = processingPopup({worker: true, sites: {[page]: {on: true}, [player]: {on: true}},
    granted: [`${page}/*`, `${player}/*`], frames: docs});
  try {
    await flush();
    assert.equal(p.$('sites').value, player);
    // The tab's frames answer slowly (a heavy page): a poll runs while the person picks the page and
    // clicks its switch.
    const run = p.chrome.scripting.executeScript;
    p.chrome.scripting.executeScript = async d => { await new Promise(r => setTimeout(r, 150)); return run(d); };
    p.$('retime').click();
    await settle();
    pick(p, page);
    assert.equal(p.$('power').getAttribute('aria-checked'), 'true', "the page's view at once");
    assert.equal(p.$('status').textContent, 'Reload the page to start.', 'no processing runs in the page: its own status');
    await new Promise(r => setTimeout(r, 300));
    assert.equal(p.$('sites').value, page, 'the poll that ran meanwhile leaves the pick');
    p.$('retime').click();
    await settle();
    p.$('power').click();
    await new Promise(r => setTimeout(r, 400));
    await flush();
    assert.equal(page in p.local.sites, false, "the page's site is turned off");
    assert.equal(p.local.sites[player].on, true, "the player's stays on");
    assert.equal(p.$('sites').value, page, 'the view stays the one chosen');
    // A site that is on with no document of it running processing: a frame may have moved on.
    p.chrome.scripting.executeScript = run;
    pick(p, player);
    delete docs[1].LuxAcrisProcessing;
    p.$('retime').click();
    await flush();
    assert.equal(p.$('status').textContent,
      'Reload the page to start. A frame that has moved on to another site follows that site.');
    // Its frame gone from the page: the site chosen stays in view and in the list, and says so.
    iframes.length = 0;
    docs.splice(1, 1);
    p.$('retime').click();
    await flush();
    assert.deepEqual([...p.$('sites').options].map(o => o.value), [page, player]);
    assert.equal(p.$('sites').value, player);
    assert.equal(p.$('status').textContent, 'No frame of this site is on this page now.');
    // Its access taken back in the browser while the popup is open: the view follows.
    await p.chrome.permissions.remove({origins: ['https://player.example/*']});
    await flush();
    assert.equal(player in p.local.sites, false);
    assert.equal(p.$('power').getAttribute('aria-checked'), 'false');
  } finally { p.dom.window.close(); }
});

test('a site the person turned on or changed a row of stays the view when a larger video shows elsewhere', async () => {
  const page = 'https://video.example', player = 'https://player.example';
  for (const act of ['switch', 'row']) {
    const docs = [tabDocument('page', page, {iframes: [['https://player.example/embed/1', 640, 360]]}),
      tabDocument('player', player)];
    const p = processingPopup({worker: true, sites: {[player]: {on: true}, ...(act === 'row' ? {[page]: {on: true}} : {})},
      granted: [`${player}/*`], frames: docs});
    try {
      await flush();
      assert.equal(p.$('sites').value, page, act);
      if (act === 'switch') p.$('power').click();
      else { p.$('contrast').value = '120'; p.$('contrast').dispatchEvent(new p.dom.window.Event('change')); }
      await flush();
      docs[1].LuxAcrisProcessing = {report: () => playing(1280, 720)};
      p.$('retime').click();
      await flush();
      assert.equal(p.$('sites').value, page, act);
    } finally { p.dom.window.close(); }
  }
});

test("the browser's answer belongs to the view it was asked in, and a site is saved on only with its access", async () => {
  const page = 'https://video.example', player = 'https://player.example';
  const docs = [tabDocument('page', page, {iframes: [['https://player.example/embed/1', 640, 360]]}),
    tabDocument('player', player)];
  // Refused after the person moved to another site: not said there, and nothing is kept.
  const granted = [];
  const p = processingPopup({worker: true, allow: false, granted, frames: docs});
  try {
    await flush();
    let answer;
    const ask = p.chrome.permissions.request;
    p.chrome.permissions.request = query => new Promise(r => { answer = () => ask(query).then(r); });
    p.$('power').click();
    pick(p, player);
    answer();
    await flush();
    assert.equal(p.$('status').textContent, 'Off', "the page's refusal is not said on the player's view");
    pick(p, page);
    assert.equal(p.$('status').textContent, 'Off');
    // Refused on the view it was asked in: said there; a later grant of that site in the browser turns
    // nothing on.
    p.chrome.permissions.request = ask;
    p.$('power').click();
    await flush();
    assert.equal(p.$('status').textContent, 'Allow access to this site to process its video.');
    p.$('retime').click();
    await flush();
    assert.equal(p.$('status').textContent, 'Allow access to this site to process its video.', 'a poll keeps the note');
    assert.deepEqual({...p.local.sites}, {});
    granted.push(`${page}/*`);
    p.on.added[0]({origins: [`${page}/*`]});
    await flush();
    assert.deepEqual({...p.local.sites}, {});
  } finally { p.dom.window.close(); }
  // A request that fails turns nothing on either.
  const q = processingPopup({worker: true, frames: docs});
  try {
    await flush();
    q.chrome.permissions.request = () => Promise.reject(new Error('the request failed'));
    q.$('power').click();
    await flush();
    assert.deepEqual({...q.local.sites}, {});
    assert.equal(q.$('status').textContent, 'Allow access to this site to process its video.');
  } finally { q.dom.window.close(); }
});

test("one click and Allow turn a site on in the click's tab, the popup open or closed by the browser; a no leaves nothing", async () => {
  const page = 'https://video.example', player = 'https://player.example';
  for (const site of [page, player]) for (const closed of [false, true]) for (const yes of [true, false]) {
    const label = JSON.stringify({site, closed, yes});
    const granted = [];
    const docs = [tabDocument('page', page, {iframes: [['https://player.example/embed/1', 640, 360]]}),
      tabDocument('player', player)];
    const doc = docs[site === page ? 0 : 1];
    const p = processingPopup({worker: true, allow: yes, granted, frames: docs});
    let q;
    try {
      await flush();
      if (site === player) pick(p, player);
      // The browser closes the popup while it asks; the person answers after.
      const ask = p.chrome.permissions.request;
      if (closed) p.chrome.permissions.request = query => {
        setTimeout(() => { p.dom.window.close(); ask(query); }, 10);
        return new Promise(() => {});
      };
      p.$('power').click();
      await new Promise(resolve => setTimeout(resolve, 50));
      await flush();
      if (yes) {
        assert.equal(p.local.sites[site].on, true, label);
        assert.ok(doc.LuxAcrisProcessing, label);
        assert.deepEqual([...new Set(p.log.filter(e => e[0] === 'execute' && e[1] !== 'func').map(e => e[2].tabId))], [5],
          label);
        continue;
      }
      assert.deepEqual({...p.local.sites}, {}, label);
      // Later that site is given access in the browser's own menu: after the popup that heard the no,
      // or after the popup was opened again, nothing kept meets that grant.
      if (closed) { q = processingPopup({}, p); await flush(); }
      granted.push(`${site}/*`);
      p.on.added[0]({origins: [`${site}/*`]});
      await flush();
      assert.deepEqual({...p.local.sites}, {}, label);
      assert.equal(doc.LuxAcrisProcessing, undefined, label);
    } finally { p.dom.window.close(); q?.dom.window.close(); }
  }
});

test('the popup asks for the site permission in the click, then starts processing there', async () => {
  const top = tabDocument('page', 'https://video.example');
  const p = processingPopup({worker: true, frames: [top]});
  try {
    await flush();
    assert.equal(p.$('site').hidden, false);
    assert.equal(p.$('host').textContent, 'video.example');
    assert.equal(p.$('controls').hidden, true);
    assert.equal(p.$('double').labels[0].textContent, 'Rescale');
    assert.deepEqual([...p.$('double').options].map(o => [o.value, o.textContent]),
      [['on', 'On'], ['off', 'Off']]);
    assert.deepEqual([...p.$('sharpen').options].map(o => [o.value, o.textContent]),
      [['auto', 'Auto · Medium'], ['off', 'Off'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High']]);
    assert.equal(p.$('sharpen').labels[0].textContent, 'Sharpening');
    assert.equal(p.$('denoise').labels[0].textContent, 'Noise reduction');
    // The rows in the players' order: Noise reduction first.
    assert.deepEqual([...p.dom.window.document.querySelectorAll('.stage select')].map(s => s.id),
      ['denoise', 'restore', 'deband', 'double', 'sharpen', 'gpuFit']);
    assert.deepEqual([...p.$('denoise').options].map(o => [o.value, o.textContent]),
      [['off', 'Off'], ['medium', 'Denoise · keeps grain'], ['strong', 'Denoise · removes grain']]);
    const before = p.log.length;
    p.$('power').click();
    assert.equal(p.log[before]?.[0], 'request', 'requested inside the gesture');
    assert.equal(p.log[before][1].join(), 'https://video.example/*');
    await flush();
    for (const [stage, label] of [['restore', 'Auto · Restore detail'], ['deband', 'Auto · Deband compressed'],
      ['sharpen', 'Auto · Medium']]) {
      assert.equal(p.$(stage).value, 'auto');
      assert.equal(p.$(stage).selectedIndex, 0);
      assert.equal(p.$(stage).options[0].textContent, label);
    }
    assert.equal(p.$('double').value, 'on');
    assert.equal(p.local.sites['https://video.example'].on, true);
    assert.equal(p.$('power').getAttribute('aria-checked'), 'true');
    assert.equal(p.$('controls').hidden, false);
    assert.ok(p.log.some(e => e[0] === 'message' && e[1] === 'processing-on' && e[2] === 'https://video.example'));
    assert.ok(top.LuxAcrisProcessing, 'the service worker starts the tab');
    p.$('deband').value = 'quality';
    p.$('deband').dispatchEvent(new p.dom.window.Event('change'));
    await flush();
    assert.equal(p.local.sites['https://video.example'].deband, 'quality');
    assert.equal(p.$('deband-note'), null, 'no note: Deband matches the player\'s');
    p.local.gates = {key: {ms: 3, at: 1}};
    p.$('retime').click();
    await flush();
    assert.deepEqual({...p.local.gates}, {}, 'Time again clears the timings');
    p.$('power').click();
    await flush();
    assert.equal('https://video.example' in p.local.sites, false, 'off forgets the site and its settings');
    assert.equal(p.$('power').getAttribute('aria-checked'), 'false');
    assert.equal(p.$('deband').value, p.dom.window.LuxAcrisLogic.DEFAULTS.deband);
    assert.deepEqual([...p.log.find(e => e[0] === 'remove')[1]], ['https://video.example/*'], 'off gives the access back');
    assert.ok(p.log.some(e => e[0] === 'message' && e[1] === 'processing-off'));
  } finally { p.dom.window.close(); }
  // Another port of the same host is still on: its permission (per host) stays.
  const q = processingPopup({worker: true, tabUrl: 'http://localhost:8080/watch', granted: ['http://localhost/*'],
    sites: {'http://localhost:8080': {on: true}, 'http://localhost:3000': {on: true}}});
  try {
    await flush();
    q.$('power').click();
    await flush();
    assert.deepEqual(Object.keys(q.local.sites), ['http://localhost:3000']);
    assert.equal(q.log.some(e => e[0] === 'remove'), false);
  } finally { q.dom.window.close(); }
});

test('the popup keeps a site off when the permission is refused, and points YouTube to the player', async () => {
  const p = processingPopup({worker: true, allow: false});
  try {
    await flush();
    p.$('power').click();
    await flush();
    assert.equal('https://video.example' in p.local.sites, false, 'a refused site is not kept');
    assert.equal(p.$('power').getAttribute('aria-checked'), 'false');
    assert.equal(p.$('status').textContent, 'Allow access to this site to process its video.');
    assert.equal(p.log.some(e => e[0] === 'register'), false);
  } finally { p.dom.window.close(); }
  const y = processingPopup({tabUrl: 'https://www.youtube.com/watch?v=x'});
  try {
    await flush();
    assert.equal(y.$('site').hidden, true);
    assert.equal(y.$('elsewhere').hidden, false);
    assert.match(y.$('elsewhere').textContent, /desktop player/);
  } finally { y.dom.window.close(); }
});

test('Double runs only while the page shows the video enlarged', async () => {
  const small = processingPage({site: {on: true, double: 'on'}, rect: [1920,1080], double: true});
  try {
    await flush();
    assert.equal(small.report().video.stages.double, 'On · Not needed (1:1)');
    assert.equal(small.counts.timed.length, 0);
  } finally { small.dom.window.close(); }
  const big = processingPage({site: {on: true, double: 'on'}, double: true, rect: [3840, 2160]});
  try {
    await flush();
    assert.equal(big.report().video.stages.double, 'On · Double');
    assert.deepEqual([...big.report().video.running], ['double']);
    assert.deepEqual(big.counts.timed.map(n => n.join('+')), ['double']);
  } finally { big.dom.window.close(); }
});

test('only the desktop end changes the page mute, and the extension leaves the page’s own elements in place',()=>{
  const files=['content.js','player-controls.js','overlay.js','background.js','popup.html','popup.js','shared.js'];
  for(const name of files) {
    const text=read(name);
    const ordinary=name==='content.js' ? text.replaceAll('\r\n','\n').replace('if(video.muted && tail.muteLabel===ui.muteLabel()) video.muted=muted;', '')
      .replace("video.muted=true;\n    video.style.visibility='hidden';", '') : text;
    assert.doesNotMatch(ordinary,/\.muted\s*=(?!=)/,`${name} sets muted outside the silent finish`);
    assert.doesNotMatch(text,/muted\s*:\s*true/,`${name} mutes a tab`);
    assert.doesNotMatch(text,/ytp-ad-|\.video-ads|ad-showing[^,']*video|ad-interrupting[^,']*video/,`${name} hides the page's own elements`);
    const messages=text.replaceAll("'YouTube is playing an ad in the browser.'",'').replaceAll("'ad'",'');
    for(const literal of messages.match(/(['"`])(?:(?!\1).)*\1/g) || [])
      assert.doesNotMatch(literal,/(?<![-.\w])ads?(?![-\w])/i,`${name}: ${literal}`);   // words, not class names
  }
});

test('pages reach only the icons the in-page controls show, at a per-session address; the description claims no more than runs',()=>{
  const manifest=JSON.parse(read('manifest.json'));
  // The in-page menus and buttons are YouTube's page: their icons must be page-reachable, but
  // under a per-session address (use_dynamic_url), so a page cannot probe for the extension.
  assert.equal(manifest.web_accessible_resources.length,1);
  const entry=manifest.web_accessible_resources[0];
  assert.equal(entry.use_dynamic_url,true);
  assert.deepEqual([...entry.matches],['https://www.youtube.com/*','https://m.youtube.com/*']);
  const icons=fs.readdirSync('edge-extension/icons').filter(f=>f.endsWith('.png'));
  assert.deepEqual([...entry.resources].sort(),icons.filter(f=>!f.startsWith('app-')).map(f=>`icons/${f}`).sort(),
    'every in-page icon, and none of the app icons');
  const scripts=manifest.content_scripts.flatMap(c=>c.js).map(read).join('\n');
  assert.doesNotMatch(scripts,/icons\/app-/);
  for(const glyph of new Set([...fs.readFileSync('tests/fixtures/menu_pages.json','utf8').matchAll(/"glyph": *"([\w-]+)"/g)].map(m=>m[1])))
    assert.ok(entry.resources.includes(`icons/${glyph}.png`),`the player's glyph ${glyph}`);
  // The desktop player takes YouTube's videos only (the content script runs there alone); other
  // sites get picture processing in the page. The description says so as running text
  // (docs/dev/names.md; tests/test_brand.py).
  assert.match(manifest.description,/^Play YouTube videos in the desktop player\. On other sites, process the picture in the page on your GPU\./);
  assert.doesNotMatch(manifest.description,/Play web videos/);
  assert.ok(manifest.description.length<=132,'the stores\' limit');
});

// Where In the page cannot run (shared.js, inPageOff): the switch plays the video in a detached window at once and the
// worker says why, keeps the reason for the session and refuses In the page with it.
const IN_PAGE_OFF_CASES = {
  browser: [{firefox: false}, {inPage: false}, false, 'Not in this browser'],
  firefox: [{firefox: true}, {inPage: false}, false, 'Not in this browser'],
  player: [{firefox: true}, {inPage: undefined}, false, 'Update the player'],
  hidden: [{firefox: true}, {}, true, 'Hidden by Firefox'],
};
for (const [name, [options, host, placeHidden, value]] of Object.entries(IN_PAGE_OFF_CASES))
  test(`where In the page cannot run (${name}), the switch plays in a detached window at once and says why`, async () => {
    const b = background(options);
    b.setResponse({ok: true, loaded: true, video: 'aqz-KE-bpKQ', ...host});
    const reply = await b.send({type: 'connect', url: URL_A, position: 3, speed: 1, paused: false, placeHidden});
    assert.equal(reply.ok, true);
    assert.equal(b.messages.find(m => m.action === 'open').mode, 'detached');
    assert.equal(reply.inPageOff.value, value);
    assert.match(reply.inPageOff.tip, /videos play in a detached window\.$/);
    assert.deepEqual({...b.storage.inPageOff}, {...reply.inPageOff});
    assert.deepEqual({...await b.send({type: 'session'})}, {ok: true, active: true, mode: 'detached', inPageOff: reply.inPageOff});
    const before = b.messages.length;
    for (const type of ['mode', 'preference'])
      assert.deepEqual({...await b.send({type, video: 'aqz-KE-bpKQ', value: 'attached'})}, {ok: false, error: reply.inPageOff.tip});
    assert.equal(b.messages.length, before, 'the player is not asked');
    assert.equal(b.storage.preferredMode, undefined, "the viewer's default stays");
    // Once it can run (a current host, the page's place given), the next switch-on plays in the page again.
    b.setResponse({ok: true, loaded: true, video: 'aqz-KE-bpKQ'});
    const again = await b.send({type: 'connect', url: URL_A, position: 3, speed: 1, paused: false});
    assert.equal(again.inPageOff, null);
    assert.equal(b.messages.filter(m => m.action === 'open').at(-1).mode, 'attached');
    assert.equal(b.storage.inPageOff, undefined);
  });

test('only a reply the host gave says the player is from before: a status that went unanswered says nothing', async () => {
  const b = background({firefox: true});
  b.silence();
  const reply = b.send({type: 'connect', url: URL_A, position: 3, speed: 1, paused: false});
  for (let i = 0; i < 10; i++) await settle();
  assert.equal(b.messages.at(-1).action, 'status');
  b.silence(false);
  b.closePort({error: {message: 'No such native application com.luxacris.player'}});
  const connected = await reply;
  assert.equal(connected.ok, true);
  assert.equal(connected.inPageOff, null);
  assert.equal(b.messages.filter(m => m.action === 'open').at(-1).mode, 'attached');
  assert.equal(b.storage.inPageOff, undefined);
});

test('a reason held for the session gives way to what the host says now, but not the page\'s own', async () => {
  for (const [first, placeHidden, now, held] of [[{inPage: undefined}, false, {inPage: true}, null],
    [{inPage: false}, false, {inPage: true}, null], [{}, true, {inPage: true}, 'Hidden by Firefox'],
    [{inPage: undefined}, false, {inPage: undefined}, 'Update the player']]) {
    const b = background({firefox: true});
    b.setResponse({ok: true, loaded: true, video: 'aqz-KE-bpKQ', ...first});
    assert.notEqual((await b.send({type: 'connect', url: URL_A, placeHidden})).inPageOff, null);
    b.setResponse({ok: true, loaded: true, video: 'aqz-KE-bpKQ', ...now});
    const status = await b.send({type: 'status'});
    assert.equal(status.inPageOff?.value ?? null, held, JSON.stringify([first, placeHidden, now]));
    assert.equal(b.storage.inPageOff?.value ?? null, held);
    assert.equal((await b.send({type: 'session'})).mode, held ? 'detached' : 'attached');
  }
});

test('where In the page cannot run, an open answered late is read from the next status, as any', async () => {
  const b = background({firefox: true});
  let opened = false;
  b.setResponse(msg => msg.action === 'open' ? (opened = true, {ok: false, busy: true, error: 'busy', inPage: false})
    : opened ? {ok: true, loaded: true, video: 'aqz-KE-bpKQ', playId: b.messages.find(m => m.action === 'open').playId,
      inPage: false}
    : {ok: true, loaded: false, inPage: false});
  const reply = await b.send({type: 'connect', url: URL_A, position: 3, speed: 1, paused: false});
  assert.equal(reply.ok, true);
  assert.equal(reply.inPageOff.value, 'Not in this browser');
  assert.equal(b.messages.find(m => m.action === 'open').mode, 'detached');
  assert.equal(b.storage.ownerVideo, 'aqz-KE-bpKQ');
});

test('Chromium asks In the page of a host from before (it plays there) and pays no mind to a page place', async () => {
  const b = background();
  b.setResponse({ok: true, loaded: true, video: 'aqz-KE-bpKQ', inPage: undefined});
  const reply = await b.send({type: 'connect', url: URL_A, placeHidden: true});
  assert.equal(reply.inPageOff, null);
  assert.equal(b.messages.find(m => m.action === 'open').mode, 'attached');
});

test('a switch-on that fails keeps no reason for In the page', async () => {
  const b = background({firefox: true});
  b.setResponse({ok: false, error: 'No such native application com.luxacris.player', inPage: undefined});
  assert.equal((await b.send({type: 'connect', url: URL_A})).ok, false);
  assert.equal(b.storage.inPageOff, undefined);
});

// Firefox (scripts/build_firefox_extension.py builds its package from these files): the background scripts run
// without importScripts, In the page is the default as in Edge and Chrome, a stage goes into the frame that asked.
test('Firefox: the background scripts run without importScripts, and In the page is the default', async () => {
  for (const firefox of [true, false]) {
    const b = background({firefox});
    assert.equal((await b.send({type:'session'})).mode, 'attached');
    assert.equal((await b.send({type:'connect',url:URL_A,position:3,speed:1,paused:false})).ok, true);
    assert.equal(b.messages.find(m=>m.action==='open').mode, 'attached');
    assert.equal((await b.send({type:'preference',value:'detached'})).ok, true);
    assert.equal((await b.send({type:'session'})).mode, 'detached');
    assert.equal((await b.send({type:'mode',video:'aqz-KE-bpKQ',value:'attached'})).ok, true);
    assert.deepEqual(b.messages.filter(m=>m.action==='mode').map(m=>m.value), ['attached']);
    assert.equal(b.storage.preferredMode, 'attached');
  }
});

test('Firefox: the sign-in names the first party where first-party isolation asks for it', async () => {
  const b = background({firefox: true, firstParty: true});
  b.setJar([{name:'SAPISID',value:'s',domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'}]);
  await b.send({type:'connect',url:URL_A});
  const reply = await b.send({type:'signin',video:'aqz-KE-bpKQ',value:true});
  assert.equal(reply.ok, true, JSON.stringify(reply));
  assert.equal(b.cookieQueries.at(-1).firstPartyDomain, 'youtube.com');
  assert.equal(b.messages.find(m=>m.action==='signin').value[0].name, 'SAPISID');
  // Chrome never names one (its cookies API has no such field), also where its cookies cannot be read.
  const c = background();
  c.setJar([{name:'SAPISID',value:'s',domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'}]);
  await c.send({type:'connect',url:URL_A});
  assert.equal((await c.send({type:'signin',video:'aqz-KE-bpKQ',value:true})).ok, true);
  assert.equal(c.cookieQueries.at(-1).firstPartyDomain, undefined);
  const d = background({firstParty: true});
  d.setJar([{name:'SAPISID',value:'s',domain:'.youtube.com',path:'/',secure:true,session:true,storeId:'1'}]);
  await d.send({type:'connect',url:URL_A});
  assert.equal((await d.send({type:'signin',video:'aqz-KE-bpKQ',value:true})).ok, false);
  assert.deepEqual(d.cookieQueries, []);
});

test('Firefox refuses a picture stage without injecting a script', async () => {
  const c = processingWorker({firefox:true});
  const sender = {tab:{id:3}, frameId:2, url:'https://a.example/watch'};
  assert.equal((await c.send({type:'processing-stage', stage:'deband'}, sender)).ok, false);
  assert.equal(c.log.some(entry => entry[0] === 'execute'), false);
});

test('the popup shows what plays: the stored default, or Detached window with the reason In the page cannot run', async () => {
  const off = {value: 'Update the player', tip: 'In the page in Firefox needs a newer desktop player: update it. Until then, videos play in a detached window.'};
  for (const [session, value, disabled, shown] of [[{preferredMode: 'detached'}, 'detached', false, null],
    [{preferredMode: 'attached', inPageOff: off}, 'detached', true, off.tip], [{inPageOff: off}, 'detached', true, off.tip]]) {
    const p = processingPopup({firefox: true, session});
    try {
      await flush();
      assert.equal(p.$('location').value, value);
      assert.equal(p.$('location').querySelector('option[value="attached"]').disabled, disabled);
      assert.equal(p.$('location-off').hidden ? null : p.$('location-off').textContent, shown);
    } finally { p.dom.window.close(); }
  }
});

test('Firefox: the popup offers In the page as the default, and Picture processing off with its reason', async () => {
  const p = processingPopup({firefox: true});
  try {
    await flush();
    const choice = p.$('location');
    assert.equal(choice.value, 'attached');
    assert.equal(choice.querySelector('option[value="attached"]').disabled, false);
    assert.equal(choice.querySelector('option[value="detached"]').disabled, false);
    // Picture processing is off with its reason, and its switch asks for no site.
    assert.equal(p.$('site').hidden, false);
    assert.equal(p.$('power').disabled, true);
    assert.equal(p.$('status').textContent,
      'Picture processing needs Edge or Chrome: Firefox does not say whether a video is HDR.');
    p.$('power').click();
    await flush();
    assert.equal(p.log.some(e => e[0] === 'request'), false);
    assert.equal(p.local.sites['https://video.example'], undefined);
  } finally { p.dom.window.close(); }
  const q = processingPopup();
  try {
    await flush();
    assert.equal(q.$('power').disabled, false);
    assert.equal(q.$('location').value, 'attached');
  } finally { q.dom.window.close(); }
});

test('Firefox: a page whose place Firefox hides says so with its switch-on, also in full screen', async () => {
  // a window whose page starts at the screen's corner (no toolbars left) still has its frame: an outer size its own
  for (const [hidden, before] of [[true, w => {w.mozInnerScreenX = 0; w.mozInnerScreenY = 0; w.outerWidth = w.innerWidth;
    w.outerHeight = w.innerHeight;}], [false, w => {w.mozInnerScreenX = 8; w.mozInnerScreenY = 86;}],
    [false, w => {w.mozInnerScreenX = 0; w.mozInnerScreenY = 0; w.outerWidth = w.innerWidth + 13;
      w.outerHeight = w.innerHeight + 13;}]]) {
    let full = false;
    const p = page(URL_A, {firefox: true, before: w => {w.matchMedia = () => ({matches: full}); before(w);}});
    await settle();
    try {
      // in full screen a page reads 0, 0 and its outer size as its own with the protection or without: the reading
      // made before holds
      full = true;
      p.w.mozInnerScreenX = 0; p.w.mozInnerScreenY = 0; p.w.outerWidth = p.w.innerWidth; p.w.outerHeight = p.w.innerHeight;
      p.el('connect').click(); await settle();
      assert.equal(p.calls.find(m => m.type === 'connect').placeHidden, hidden);
    } finally { p.dom.window.close(); }
  }
  const tracker = (() => { const p = page(); const t = p.w.LuxAcrisOverlay(); p.dom.window.close(); return t; })();
  assert.equal(tracker.hidesPlace(), false, 'Chromium: no such place to hide');
});

test('a page restored into a running session shows the reason the worker holds, in the gear', async () => {
  const off = {value: 'Update the player', tip: 'In the page in Firefox needs a newer desktop player: update it. Until then, videos play in a detached window.'};
  const p = page(URL_A, {firefox: true, before: w => {
    const send = w.chrome.runtime.sendMessage;
    w.chrome.runtime.sendMessage = async msg => msg.type === 'session'
      ? {ok: true, active: true, mode: 'detached', inPageOff: off} : send(msg);
  }});
  try {
    for (let i = 0; i < 10; i++) await settle();
    p.w.document.querySelector('.ytp-settings-button').click();
    const rows = () => [...p.w.document.querySelectorAll('.luxacris-menu button')];
    rows().find(b => b.textContent.includes('Playback location')).click();
    const inPage = rows().find(b => b.textContent.includes('In the page'));
    assert.equal(inPage.disabled, true);
    assert.equal(inPage.title, off.tip);
  } finally { p.dom.window.close(); }
});

test('the page says once why the video plays on in the player\'s own window, and its status keeps the gear', async () => {
  const p = page(URL_A, {firefox: true});await settle();
  try {
    const text = 'The video could not be placed over this page, so it plays in a detached window.';
    p.el('connect').click();await settle();
    p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,
      speed:1.5,mode:'detached',unplaced:{id:1,text},inPageOff:{value:'Hidden by Firefox',tip:'hidden'}});
    await p.tick();await settle();
    assert.equal(p.el('note').textContent.includes(text), true);
    const now = p.w.Date.now.bind(p.w.Date);
    p.w.Date.now = () => now() + 5000;               // the next status, a second later
    p.w.document.querySelector('.ytp-settings-button').click();
    const rows = () => [...p.w.document.querySelectorAll('.luxacris-menu button')];
    rows().find(b => b.textContent.includes('Playback location')).click();
    assert.equal(rows().find(b => b.textContent.includes('In the page')).disabled, true);
    p.w.document.querySelector('.ytp-settings-button').click();
    p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:43,duration:100,paused:false,
      speed:1.5,mode:'detached',unplaced:{id:1,text},inPageOff:null,notice:{id:9,text:'Restarted.'}});
    await p.tick();await settle();
    assert.equal(p.el('note').textContent.includes(text), false, 'once');
  } finally { p.dom.window.close(); }
});

test('where In the page cannot run, the page says why and the gear greys it with the reason', async () => {
  const p = page(URL_A, {firefox: true});await settle();
  try {
    const off = {value: 'Hidden by Firefox', tip: "Firefox's fingerprinting protection hides where the page is on the screen, so videos play in a detached window."};
    p.setResponse({ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,
      speed:1.5,mode:'detached',inPageOff:off});
    p.el('connect').click();await settle();
    assert.equal(p.w.document.querySelector('.luxacris-note').textContent.includes(off.tip), true);
    p.w.document.querySelector('.ytp-settings-button').click();
    const rows = () => [...p.w.document.querySelectorAll('.luxacris-menu button')];
    rows().find(b => b.textContent.includes('Playback location')).click();
    const inPage = rows().find(b => b.textContent.includes('In the page'));
    const detached = rows().find(b => b.textContent.includes('Detached window'));
    assert.deepEqual([inPage.disabled, detached.disabled], [true, false]);
    // greyed, saying why on its own row: in short beside it, whole as its tip
    assert.equal(inPage.querySelector('.luxacris-value').textContent, off.value);
    assert.equal(inPage.title, off.tip);
    assert.equal(detached.getAttribute('aria-checked'), 'true');
    assert.equal(p.w.getComputedStyle(inPage.querySelector('.luxacris-value')).whiteSpace, 'normal');
  } finally { p.dom.window.close(); }
});

test('Firefox: the in-page Playback location offers In the page and Detached window', async () => {
  const p = page(URL_A, {firefox: true});await settle();
  try {
    p.el('connect').click();await settle();     // the player's reply names no location: the page's default shows
    assert.equal(p.calls.find(m => m.type === 'connect').type, 'connect');
    p.w.document.querySelector('.ytp-settings-button').click();
    const rows = () => [...p.w.document.querySelectorAll('.luxacris-menu button')];
    const location = rows().find(b => b.textContent.includes('Playback location'));
    assert.match(location.textContent, /In the page/);
    location.click();
    const inPage = rows().find(b => b.textContent.includes('In the page'));
    const detached = rows().find(b => b.textContent.includes('Detached window'));
    assert.deepEqual([inPage.disabled, detached.disabled], [false, false]);
    assert.deepEqual([inPage.getAttribute('aria-checked'), detached.getAttribute('aria-checked')], ['true', 'false']);
    assert.equal(inPage.querySelector('.luxacris-value').textContent, '');
    detached.click();await settle();
    assert.deepEqual(p.calls.filter(m => ['mode', 'preference'].includes(m.type)).map(m => m.value), ['detached']);
  } finally { p.dom.window.close(); }
});

test('only a normal tab can ask the desktop player to remember a video',async()=>{
  for(const [tab,pageStart,want] of [[{incognito:false},false,'auto'],[{incognito:false},true,'page'],
    [{incognito:true},false,'off'],[{incognito:true},true,'off'],[{},false,'off'],[{},true,'off']]) {
    const b=background();
    await b.send({type:'connect',url:URL_A,pageStart},1,URL_A,0,tab);
    assert.equal(b.messages.find(m=>m.action==='open').history,want);
  }
});

test('the page hands over its current time and only a viewer seek claims that time',async()=>{
  assert.equal(JSON.parse(read('manifest.json')).content_scripts.find(entry=>entry.js.includes('content.js')).run_at,
    'document_start');
  for(const kind of ['ordinary','page seek','timeline','keyboard','script input','other element','ad','ad before','ad after','next visit']) {
    const p=page();
    const d=p.w.document, bar=d.querySelector('.ytp-progress-bar'), player=d.querySelector('#movie_player');
    if(kind==='ad' || kind==='ad before') player.classList.add('ad-showing');
    if(kind==='keyboard') d.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'l',bubbles:true}));
    else if(!['ordinary','page seek'].includes(kind)) {
      const press=new p.w.MouseEvent('pointerdown',{button:0,bubbles:true});
      bar.dispatchEvent(kind==='script input' ? p.fromPage(press) : press);
    }
    if(kind==='ad before') player.classList.remove('ad-showing');
    if(kind==='ad after') player.classList.add('ad-showing');
    const target=kind==='other element' ? player.appendChild(d.createElement('video')) : p.video;
    p.video.currentTime=120;
    if(kind!=='ordinary') target.dispatchEvent(new p.w.Event('seeking'));
    if(kind==='ad after') player.classList.remove('ad-showing');
    if(kind==='next visit') {
      d.dispatchEvent(new p.w.Event('yt-navigate-start'));
      d.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    }
    await settle();  // the input above can happen before the controls are installed
    p.el('connect').click();await settle();
    const open=p.calls.find(m=>m.type==='connect');
    assert.deepEqual([open.position,open.pageStart],[['ad','next visit'].includes(kind) ? 0 : 120,['timeline','keyboard'].includes(kind)],kind);
    p.dom.window.close();
  }
});

test('a timestamp link keeps the page time after it plays on',async()=>{
  for(const [stamp,own] of [['120s',900],['0',15]]) {
    const p=page(URL_A+'&t='+stamp);await settle();p.video.currentTime=own;
    p.el('connect').click();await settle();
    const open=p.calls.find(m=>m.type==='connect');
    assert.deepEqual([open.position,open.pageStart],[own,true]);
    p.dom.window.close();
  }
});

test('the timestamp from stall recovery is not a viewer pick',async()=>{
  const r=restoring(), {p,reloads}=r;await settle();await r.closeAt();
  r.later(11000);await p.tick();
  const marker=p.w.sessionStorage.getItem('luxacris-return-stamp');
  assert.ok(marker);p.dom.window.close();
  const q=page(reloads[0],{before:w=>w.sessionStorage.setItem('luxacris-return-stamp',marker)});
  await settle();q.video.currentTime=180;
  q.el('connect').click();await settle();
  const open=q.calls.find(m=>m.type==='connect');
  assert.deepEqual([open.position,open.pageStart],[180,false]);
  assert.equal(q.w.sessionStorage.getItem('luxacris-return-stamp'),null);
  q.dom.window.close();
});

test('a clock still at the previous seek does not overwrite a newly followed timestamp',async()=>{
  const p=page();await settle();
  p.video.currentTime=14;p.video.dispatchEvent(new p.w.Event('seeking'));
  const link=p.w.document.body.appendChild(p.w.document.createElement('a'));
  link.href=URL_A+'&t=90';link.onclick=event=>event.preventDefault();link.click();
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',link.href);
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
  const preview=p.w.document.body.appendChild(p.w.document.createElement('video'));
  preview.dispatchEvent(new p.w.Event('seeking'));
  p.el('connect').click();await settle();
  const open=p.calls.find(m=>m.type==='connect');
  assert.deepEqual([open.position,open.pageStart],[90,true]);
  p.dom.window.close();
});

test('a timestamp clicked in the same page can seek without changing the address',async()=>{
  const p=page();await settle();
  const link=p.w.document.body.appendChild(p.w.document.createElement('a'));
  link.href=URL_A+'&t=37';link.onclick=event=>event.preventDefault();
  link.click();p.video.currentTime=37;p.video.dispatchEvent(new p.w.Event('seeking'));
  p.video.currentTime=42;p.el('connect').click();await settle();
  const open=p.calls.find(m=>m.type==='connect');
  assert.deepEqual([open.position,open.pageStart],[42,true]);
  p.dom.window.close();
});


test('a measured zero after a seek is handed over on a timestamped page',async()=>{
  for(const [ready,expected] of [[1,0],[0,120]]) {
    const p=page(URL_A+'&t=120');await settle();
    const bar=p.w.document.querySelector('.ytp-progress-bar');
    bar.dispatchEvent(new p.w.MouseEvent('pointerdown',{button:0,bubbles:true}));
    p.video.currentTime=0;p.video.dispatchEvent(new p.w.Event('seeking'));
    Object.defineProperty(p.video,'readyState',{value:ready});
    p.el('connect').click();await settle();
    const open=p.calls.find(m=>m.type==='connect');
    assert.deepEqual([open.position,open.pageStart],[expected,true]);
    p.dom.window.close();
  }
});

test('a cold timestamp opens a new handoff only when the viewer followed it',async()=>{
  for(const [referrer,picked] of [['',true],['https://example.org/',true],[URL_A,true],
    ['https://www.youtube.com/feed/history',false],[URL_B,false]]) {
    const p=page(URL_A+'&t=90',{before:w=>{
      Object.defineProperty(w.document,'referrer',{value:referrer});
      const send=w.chrome.runtime.sendMessage;
      w.chrome.runtime.sendMessage=msg=>msg.type==='session' ? Promise.resolve({ok:true,active:true}) : send(msg);
    }});
    await settle();
    const opens=p.calls.filter(m=>m.type==='connect');
    assert.deepEqual(opens.map(m=>[m.position,m.pageStart]),picked ? [[90,true]] : [],referrer);
    if(picked) assert.equal(opens[0].fromVideo,'aqz-KE-bpKQ');
    else assert.ok(p.calls.some(m=>m.type==='status'));
    p.dom.window.close();
  }
});

test('a timestamp supplied on YouTube navigation is an ordinary start',async()=>{
  const p=page(URL_A+'&t=19');await settle();
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
  p.w.history.pushState({},'',URL_B+'&t=120');
  p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));
  p.video.currentTime=120;p.el('connect').click();await settle();
  const open=p.calls.find(m=>m.type==='connect');
  assert.deepEqual([open.position,open.pageStart],[120,false]);
  p.dom.window.close();
});

test('a seek gesture belongs to the current interaction and main video',async()=>{
  for(const kind of ['digit','typing','unused key','key released','cancelled','pointer released','ad',
    'new video element','held drag','landing drag','replay','pagehide']) {
    const p=page();await settle();
    const w=p.w,d=w.document,player=d.querySelector('#movie_player'),bar=player.querySelector('.ytp-progress-bar');
    let video=p.video;
    if(['digit','typing','unused key','key released'].includes(kind)) {
      const field=kind==='typing' ? d.body.appendChild(d.createElement('input')) : d.body;
      field.dispatchEvent(new w.KeyboardEvent('keydown',{key:'7',bubbles:true}));
      if(kind==='unused key') video.dispatchEvent(new w.Event('timeupdate'));
      if(kind==='key released') {
        field.dispatchEvent(new w.KeyboardEvent('keyup',{key:'7',bubbles:true}));
        await new Promise(resolve=>w.setTimeout(resolve,0));
      }
    } else {
      if(kind==='replay') Object.defineProperty(video,'ended',{value:true,configurable:true});
      const control=kind==='replay' ? player.querySelector('.ytp-play-button') : bar;
      control.dispatchEvent(new w.MouseEvent('pointerdown',{button:0,bubbles:true}));
      if(kind==='held drag') video.dispatchEvent(new w.Event('timeupdate'));
      if(kind==='cancelled') bar.dispatchEvent(new w.Event('pointercancel',{bubbles:true}));
      if(kind==='pointer released' || kind==='landing drag') {
        if(kind==='landing drag') Object.defineProperty(video,'seeking',{value:true});
        bar.dispatchEvent(new w.Event('pointerup',{bubbles:true}));
        await new Promise(resolve=>w.setTimeout(resolve,0));
      }
      if(kind==='ad') {
        player.classList.add('ad-showing');video.dispatchEvent(new w.Event('seeking'));player.classList.remove('ad-showing');
      }
      if(kind==='new video element') {
        const next=d.createElement('video');next.className=video.className;
        next.pause=()=>{};video.replaceWith(next);video=next;
      }
    }
    if(kind==='replay') Object.defineProperty(video,'ended',{value:false});
    else video.dispatchEvent(new w.Event('seeking'));
    if(kind==='pagehide') {
      w.dispatchEvent(new w.PageTransitionEvent('pagehide',{persisted:true}));
      w.dispatchEvent(new w.PageTransitionEvent('pageshow',{persisted:true}));
      await settle();
    }
    p.el('connect').click();await settle();
    assert.equal(p.calls.find(m=>m.type==='connect').pageStart,['digit','held drag','landing drag','replay'].includes(kind),kind);
    p.dom.window.close();
  }
});

test('the YouTube controls can install when the document root arrives',async()=>{
  let html;
  const p=page(URL_A,{before:w=>{html=w.document.documentElement;html.remove();}});
  assert.equal(html.dataset.luxacrisInstalled,undefined);
  p.w.document.appendChild(html);await settle();
  assert.ok(p.el('connect'));p.dom.window.close();
});


test('the owning tab keeps its paused viewing across reload, history and tab restoration',async()=>{
  const url=URL_A+'&t=120';
  const p=page(url);await settle();
  p.w.history.replaceState({pageData:17},'');
  p.el('connect').click();await settle();
  const used=p.w.history.state;
  assert.equal(used.pageData,17);
  p.dom.window.close();
  for(const [navigation,state,active] of [['reload',null,true],['back_forward',null,true],
    ['navigate',used,true],['navigate',used,false],['navigate',null,true]]) {
    const q=page(url,{navigation,before:w=>{
      w.history.replaceState(state,'');
      const send=w.chrome.runtime.sendMessage;
      w.chrome.runtime.sendMessage=msg=>msg.type==='session' ? Promise.resolve({ok:true,active}) : send(msg);
    }});
    q.setResponse({ok:true,loaded:true,video:'aqz-KE-bpKQ',position:400,duration:900,paused:true,speed:1.75});
    await settle();
    if(!active) {q.el('connect').click();await settle();}
    const opens=q.calls.filter(m=>m.type==='connect');
    if(active && (state || navigation!=='navigate')) {
      assert.deepEqual(opens,[]);
      assert.ok(q.calls.some(m=>m.type==='status'));
    } else assert.deepEqual(opens.map(m=>m.pageStart),[active]);
    q.dom.window.close();
  }
});

test('a clicked timestamp in text travels to the next video; a listing is ordinary progress',async()=>{
  for(const kind of ['description','comment','thumbnail','title','card title','playlist','unobserved']) {
    const p=page();await settle();
    const d=p.w.document, link=d.body.appendChild(d.createElement('a'));
    link.href=URL_B+'&t=720';link.textContent='Part 1 recap at 12:00';link.onclick=e=>e.preventDefault();
    if(kind==='thumbnail') link.appendChild(d.createElement('img'));
    if(kind==='title') link.id='video-title';
    if(kind==='card title') link.className='yt-lockup-metadata-view-model__title';
    if(kind==='playlist') d.body.appendChild(d.createElement('ytd-playlist-panel-video-renderer')).append(link);
    if(kind!=='unobserved') link.click();
    d.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',link.href);
    d.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    p.el('connect').click();await settle();
    const open=p.calls.find(m=>m.type==='connect');
    assert.deepEqual([open.position,open.pageStart],[720,['description','comment'].includes(kind)],kind);
    p.dom.window.close();
  }
});

test('an observed timestamp click takes precedence over the new document referrer',async()=>{
  for(const listing of [false,true]) {
    const p=page();await settle();
    const link=p.w.document.body.appendChild(p.w.document.createElement('a'));
    link.href=URL_B+'&t=720';link.onclick=e=>e.preventDefault();
    if(listing) link.id='video-title';
    link.click();
    p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide'));
    const storage=Object.entries(p.w.sessionStorage);
    p.dom.window.close();
    const q=page(link.href,{before:w=>{
      for(const [key,value] of storage) w.sessionStorage.setItem(key,value);
      Object.defineProperty(w.document,'referrer',{value:listing ? '' : URL_A});
    }});
    await settle();q.el('connect').click();await settle();
    assert.equal(q.calls.find(m=>m.type==='connect').pageStart,!listing);
    assert.equal(q.w.sessionStorage.length,0);
    // Even an ordinary timestamped listing is a used entry if the browser restores it with no referrer.
    assert.equal(q.w.history.state.luxacrisTimestampUsed,true);
    q.dom.window.close();
  }
});

test('an automatic handoff uses only a clock reported for the incoming playlist entry',async()=>{
  for(const [target,reported,want] of [[URL_B,700,700],[URL_B,null,0],[URL_B+'&t=80',null,80],[URL_B+'&t=80',0,0]]) {
    const p=page();await settle();
    p.video.currentTime=110;p.video.dispatchEvent(new p.w.Event('timeupdate'));
    p.el('connect').click();await settle();
    const d=p.w.document;
    d.dispatchEvent(new p.w.Event('yt-navigate-start'));
    p.w.history.pushState({},'',target);
    if(reported!==null) {
      p.video.currentTime=reported;p.video.dispatchEvent(new p.w.Event('timeupdate'));
    }
    d.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    await p.tick();await settle();
    const open=p.calls.filter(m=>m.type==='connect').at(-1);
    assert.deepEqual([open.url,open.position,open.pageStart],[target,want,false]);
    p.dom.window.close();
  }
});

test('going back to a timestamp by history does not pick it again',async()=>{
  for(const mode of ['in-page back','back-forward cache']) {
    const p=page(URL_A+'&t=120');await settle();
    const d=p.w.document;
    if(mode==='in-page back') {
      p.w.history.pushState({},'',URL_B);d.dispatchEvent(new p.w.Event('yt-navigate-finish'));
      p.w.history.replaceState({},'',URL_A+'&t=120');d.dispatchEvent(new p.w.Event('yt-navigate-finish'));
    } else {
      p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide',{persisted:true}));
      p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow',{persisted:true}));await settle();
    }
    p.el('connect').click();await settle();
    assert.equal(p.calls.find(m=>m.type==='connect').pageStart,false,mode);
    p.dom.window.close();
  }
});

test('the timestamp supplies the starting time until the page seeks there',async()=>{
  const p=page(URL_A+'&t=120');await settle();p.video.currentTime=0;
  p.video.dispatchEvent(new p.w.Event('timeupdate'));
  p.el('connect').click();await settle();
  const open=p.calls.find(m=>m.type==='connect');
  assert.deepEqual([open.position,open.pageStart],[120,true]);
  p.dom.window.close();
});

test('private Firefox tabs stay signed out even with a saved choice and a granted ordinary window', async () => {
  const b=background({firefox:true}), tab={incognito:true};
  b.local.signInIncognito=true;
  const send=message=>b.send(message,1,URL_A,0,tab);
  assert.equal((await send({type:'connect',url:URL_A,position:0})).ok,true);
  assert.equal(b.messages.find(m=>m.action==='open').cookies,null);
  const issue=(await send({type:'signin',value:true,video:'aqz-KE-bpKQ'})).signinIssue;
  assert.equal(issue.disabled,true);
  assert.match(issue.tip,/private Firefox windows/);
  assert.deepEqual(b.cookieQueries,[]);
  assert.equal(b.messages.some(m=>m.action==='signin'),false);
  assert.equal((await send({type:'status'})).signinIssue.tip,issue.tip);
});

test('Firefox releases the complete sign-in grant and tells the active player when either part is revoked', async () => {
  for (const change of [{permissions:['cookies']},{data_collection:['websiteContent']}]) {
    const b=background({firefox:true});
    b.storage.ownerTab=1; b.storage.ownerVideo='aqz-KE-bpKQ'; b.local.signIn=true;
    b.permissionRemoved(change);
    await settle(); await settle();
    assert.equal(b.local.signIn,false);
    assert.deepEqual([...b.apis],[]);
    assert.deepEqual(b.messages.filter(m=>m.action==='signin').map(m=>[m.video,m.value]), [[b.storage.ownerVideo,null]]);
  }
});

test('the private Firefox popup shows why browser sign-in is off', async () => {
  const p = processingPopup({firefox:true,incognito:true});
  try {
    await flush();
    assert.equal(p.$('signin').disabled,true);
    assert.equal(p.$('signin').getAttribute('aria-checked'),'false');
    assert.match(p.$('signin-state').textContent,/private Firefox windows.*temporary file/);
  } finally { p.dom.window.close(); }
});

test('Rescale follows the fitted picture and the Double that fits this GPU', async () => {
  const size = [640, 360], site = {on: true, double: 'on'};
  const p = processingPage({size, rect: size, site, double: true, stages: ['upscale', 'downscale'],
    cost: {double: 3, upscale: 2, downscale: 2}});
  try {
    await flush();
    for (const [ratio, expected] of [[1, []], [1.6, ['upscale']], [1.75, ['double', 'downscale']],
      [2, ['double']], [2.25, ['double', 'upscale']], [0.25, ['downscale']], [0.125, []]]) {
      p.state.rect = size.map(n => Math.round(n * ratio));
      await p.event('resize');
      assert.deepEqual([...p.report().video.running], expected, String(ratio));
      const status = expected.length ? 'On · ' + expected.map(s => s[0].toUpperCase() + s.slice(1)).join(' → ')
        : ratio === 1 ? 'On · Not needed (1:1)' : 'On · Browser scaling (very small picture)';
      assert.equal(p.report().video.stages.double, status);
    }
    p.state.rect = [800, 450];
    await p.event('resize');
    const before = p.counts.timed.length;
    p.state.rect = [880, 495];
    await p.event('resize');
    assert.equal(p.counts.timed.length, before + 1);
    assert.deepEqual([...p.counts.timeOptions.at(-1).fullSize], [880, 495]);
    assert.deepEqual([...p.counts.views.at(-1).fullSize], [880, 495]);
  } finally { p.dom.window.close(); }
});

test('Rescale enlarges from the source and names Double when its timing exceeds the interval', async () => {
  const p = processingPage({site: {on: true, double: 'on'}, size: [640,360], rect: [1120,630],
    stages: ['upscale', 'downscale'], double: true, cost: {double: 100, upscale: 2, downscale: 2}});
  try {
    await flush();
    for (let i=0; i<5; i++) await p.frame(i/30);
    assert.deepEqual([...p.report().video.running], ['upscale']);
    assert.match(p.report().video.stages.double, /^On · Upscale \(Double too slow on this GPU/);
  } finally { p.dom.window.close(); }
});

test('a video whose first frame is unreadable waits for presentation, including while paused', async () => {
  for (const paused of [true, false]) {
    for (const error of [null, 'InvalidStateError']) {
      const p = processingPage({site:{on:false}, size:[640,360], rect:[640,360], frameError:'InvalidStateError'});
      try {
        await flush();
        Object.defineProperty(p.video, 'paused', {value:paused, configurable:true});
        await p.change({on:true,double:'on',brightness:1});
        assert.deepEqual({...p.report().video.stages}, {double:'Waiting for the video…', levels:'Waiting for the video…'});
        assert.equal(p.report().video.fit, null);
        assert.deepEqual([...p.report().video.running], []);
        Object.defineProperty(p.video, 'paused', {value:false});
        await p.event('play');
        p.state.frameError = error;
        await p.frame(0);
        assert.deepEqual([...p.report().video.running], error ? [] : ['levels']);
        assert.equal(p.report().video.status, error ? 'Off · protected video' : null);
      } finally { p.dom.window.close(); }
    }
  }
});

test('Rescale keeps a confirmed source refusal while Compare original is on', async () => {
  const p = processingPage({site:{on:true,double:'on',brightness:1}, size:[640,360], rect:[960,540],
    stages:['upscale'], cost:{upscale:1,levels:1}});
  try {
    await flush();
    assert.deepEqual([...p.report().video.running], ['upscale','levels']);
    p.w.LuxAcrisProcessing.setCompare(true);
    assert.equal(p.report().video.stages.double, 'Held while Compare original is on');
    p.state.frameError = 'SecurityError';
    await p.event('loadeddata');
    const video = p.report().video;
    assert.equal(video.compare, true);
    assert.equal(video.stages.double, "Off · this site's video cannot be read");
    assert.deepEqual([...video.running], []);
  } finally { p.dom.window.close(); }
});

test('Rescale explains browser pinch zoom at layout 1:1', async () => {
  const p = processingPage({site: {on:true,double:'on',brightness:1}, size:[640,360], rect:[640,360]});
  try {
    await flush();
    Object.defineProperty(p.w, 'visualViewport', {value:{scale:1.25}});
    assert.equal(p.report().video.stages.double, 'On · Browser scaling (pinch zoom)');
  } finally { p.dom.window.close(); }
});

test('Rescale explains an empty picture until another video is selected', async () => {
  const p = processingPage({site:{on:true,double:'on',brightness:1}, size:[640,360], rect:[640,360]});
  try {
    await flush();
    p.state.rect = [0,360];
    await p.frame(1/30);
    assert.equal(p.report().video.stages.double, 'Off · the picture has no visible size');
  } finally { p.dom.window.close(); }
});

test('a slow scaler stays off and the row names what draws the picture', async () => {
  for (const [width, height, stage] of [[960, 540, 'Upscale'], [320, 180, 'Downscale']]) {
    const p = processingPage({site: {on: true, double: 'on', brightness: 1}, size: [640, 360],
      rect: [width, height], stages: ['upscale', 'downscale'], cost: {upscale: 100, downscale: 100}});
    try {
      await flush();
      for (let i=0; i<5; i++) await p.frame(i/30);
      assert.deepEqual([...p.report().video.running], ['levels']);
      assert.ok(p.report().video.stages.double.startsWith('On · Bilinear (' + stage + ' too slow on this GPU'));
    } finally { p.dom.window.close(); }
  }
});

test('Rescale tries the source scaler when the complete Double chain exceeds the interval', async () => {
  for (const [width, height] of [[1120,630], [1600,900]]) {
    const p = processingPage({size: [640,360], rect: [width,height], site: {on:true,double:'on'}, double: true,
      stages: ['upscale','downscale'], cost: {double:20,upscale:20,downscale:20}});
    try {
      await flush();
      for (let i=0; i<5; i++) await p.frame(i/30);
      assert.deepEqual([...p.report().video.running], ['upscale']);
      assert.equal(p.report().video.stages.double, 'On · Upscale (Double too slow on this GPU)');
    } finally { p.dom.window.close(); }
  }
});

function scalerScript(name, text = read(`processing/${name}.js`)) {
  const page = vm.createContext({GPUShaderStage: {COMPUTE: 4}, GPUBufferUsage: {UNIFORM: 64, COPY_DST: 8},
    GPUTextureUsage: {TEXTURE_BINDING: 4, STORAGE_BINDING: 8, COPY_DST: 2}});
  vm.runInContext(text, page);
  return name === 'upscale' ? page.LuxAcrisUpscale : page.LuxAcrisDownscale;
}
// A device that records the textures a scaler makes, what it writes, and makes the rest as given.
function scalerDevice() {
  const made = {textures: [], tableWrites: [], uniforms: []};
  made.device = {
    createTexture: d => {
      const t = {size: [...d.size], format: d.format, dimension: d.dimension, destroyed: false,
        createView: () => ({of: t}), destroy() { t.destroyed = true; }};
      made.textures.push(t);
      return t;
    },
    queue: {writeTexture: (dst, bytes) => made.tableWrites.push([dst.texture, bytes]),
      writeBuffer: (b, at, data) => made.uniforms.push([...data])},
    createBindGroupLayout: d => d, createPipelineLayout: d => d, createShaderModule: d => d,
    createComputePipelineAsync: async d => ({label: d.compute.module.label, layout: d.layout.bindGroupLayouts[0]}),
    createBuffer: d => ({uniform: true, destroy() {}}), createSampler: () => ({sampler: true}), createBindGroup: d => d,
  };
  return made;
}
const scalerReads = g => Array.from(g.entries, e => e.resource.of || e.resource);
function recordingPass(log) {
  return {setPipeline: p => log.push(p.label), setBindGroup: (i, g) => log.push(g), dispatchWorkgroups: (...n) => log.push(n)};
}

test('Upscale and Downscale run the passes the player picks for each size and end at the size shown', () => {
  const L = processingLogic();
  const up = scalerScript('upscale'), down = scalerScript('downscale');
  assert.equal(up.available(), null);
  assert.equal(down.available(), null);
  const passes = (s, ...size) => Array.from(s.plan(...size).steps, t => [t.pass, ...t.size]);
  // The passes the player's shader runs at each size, in its order: [pass, width, height].
  assert.deepEqual(passes(up, 1920, 1080, 2880, 1620), [[0, 2880, 1080], [1, 2880, 1620]]);
  assert.deepEqual(passes(up, 1920, 1080, 3840, 2160), [[0, 3840, 1080], [2, 3840, 2160]]);
  assert.deepEqual(passes(up, 1920, 1080, 2560, 1440), [[0, 2560, 1080], [3, 2560, 1440]]);
  assert.deepEqual(passes(up, 1281, 721, 1921, 1081), [[0, 1921, 721], [3, 1921, 1081]]);
  assert.deepEqual(passes(up, 1920, 1080, 2560, 1080), [[4, 2560, 1080]]);
  assert.deepEqual(passes(up, 1920, 1080, 1920, 1440), [[5, 1920, 1440]]);
  assert.deepEqual(passes(up, 1920, 1080, 1920, 1080), []);
  assert.deepEqual(passes(down, 3840, 2160, 2560, 1440), [[0, 2560, 2160], [3, 2560, 1440]]);
  assert.deepEqual(passes(down, 3840, 2160, 1280, 720), [[1, 1280, 2160], [4, 1280, 720]]);
  assert.deepEqual(passes(down, 3840, 2160, 640, 360), [[2, 640, 2160], [5, 640, 360]]);
  assert.deepEqual(passes(down, 3840, 2160, 2560, 720), [[0, 2560, 2160], [4, 2560, 720]]);
  // Every size the page gives a scaler (logic.rescale; Downscale above its minimum, as the page asks) ends at
  // the size shown.
  const factors = [1, 1.001, 1.25, 4 / 3, 1.5, 1.5004, 2, 2.5, 3, 4, 0.99, 0.75, 2 / 3, 0.5, 0.4999, 0.3, 0.25, 0.2499,
    0.2, 0.15, 0.143, 0.1429, 0.1428];
  let checked = 0;
  for (const [w, h] of [[640, 360], [1920, 1080], [1279, 719], [3840, 2160], [7, 5]]) {
    for (const fx of factors) for (const fy of factors) {
      const x = Math.max(1, Math.round(w * fx)), y = Math.max(1, Math.round(h * fy));
      const kind = L.rescale([w, h], [x, y], false);
      if (kind === 'downscale' && (x <= w * down.minimum || y <= h * down.minimum)) continue;
      if (kind !== 'upscale' && kind !== 'downscale') continue;
      assert.deepEqual([...(kind === 'upscale' ? up : down).plan(w, h, x, y).size], [x, y], `${w}x${h} -> ${x}x${y}`);
      checked++;
    }
  }
  assert.ok(checked > 300);
  for (const w of [7, 100, 1920, 3840, 7777, 10000, 20000]) {
    for (let x = Math.floor(w * down.minimum) - 3; x <= Math.floor(w * down.minimum) + 3; x++) {
      const size = down.plan(w, w, x, x).size;
      assert.equal(size[0] === x && size[1] === x, !(x <= w * down.minimum), `${w} -> ${x}`);
    }
  }
});

test('a scaler encodes the passes into textures of their sizes, each reading the picture, what the pass before saved and the tables', async () => {
  const {device, textures, tableWrites, uniforms} = scalerDevice();
  const scaler = await scalerScript('upscale').create(device);
  assert.equal(scaler.resizes, true);
  // The table: one texture of the player's values, written once.
  const [table] = textures;
  assert.deepEqual([table.size, table.format, table.dimension], [[1028], 'rgba32float', '1d']);
  assert.equal(tableWrites.length, 1);
  const hex = /"data":"([0-9a-f]+)"/.exec(read('processing/upscale.js'))[1];
  assert.equal(hex.length, 1028 * 16 * 2);
  assert.ok(Buffer.from(tableWrites[0][1]).equals(Buffer.from(hex, 'hex')));
  const log = [], pass = recordingPass(log);
  const src = {picture: true};
  const out = scaler.encode(pass, src, 1920, 1080, 3840, 2160);
  const [across, down] = textures.slice(1);
  assert.deepEqual([across.size, down.size], [[3840, 1080], [3840, 2160]]);
  assert.deepEqual(uniforms, [[3840, 2160]]);
  assert.equal(out.of, down);
  const reads = scalerReads;
  assert.equal(log[0], 'upscale 1');
  assert.deepEqual(reads(log[1]).slice(1), [across, {sampler: true}, src, table.createView().of]);
  assert.deepEqual(log[2], [480, 135]);
  assert.equal(log[3], 'upscale 3');
  assert.deepEqual(reads(log[4]).slice(1), [down, {sampler: true}, src, across]);
  assert.deepEqual(log[5], [240, Math.ceil(2160 / 7)]);
  assert.equal(log.length, 6);
  // The same sizes again make nothing new; another picture is read where the first was; another size replaces the
  // textures; the end of the scaler, the rest.
  scaler.encode(pass, src, 1920, 1080, 3840, 2160);
  assert.equal(textures.length, 3);
  const other = {picture: 2};
  scaler.encode(pass, other, 1920, 1080, 3840, 2160);
  assert.equal(reads(log.at(-5))[3], other);
  assert.equal(reads(log.at(-2))[3], other);
  scaler.encode(pass, src, 1920, 1080, 2560, 1080);
  assert.deepEqual(textures.slice(3).map(t => t.size), [[2560, 1080]]);
  assert.ok(across.destroyed && down.destroyed);
  assert.equal(log.at(-3), 'upscale 5');
  scaler.destroy();
  assert.ok(textures[3].destroyed);
  assert.ok(!table.destroyed);
});

test('a scaler gives the next pass the picture a pass leaves, and stops at a read of what no pass made or at another end size', async () => {
  const pass = o => ({code: '', when: ['1'], width: ['HOOKED.w'], height: ['HOOKED.h'], block: [8, 8], bind: ['HOOKED'],
    save: null, ...o});
  const host = passes => scalerScript('upscale', read('processing/upscale.js')
    .replace(/const PASSES = \[.*?\], TABLES = \{.*?\}, /s, `const PASSES = ${JSON.stringify(passes)}, TABLES = {}, `));
  // A pass that saves nothing gives the next its picture (HOOKED) and size: the second's condition no longer holds.
  const chain = host([pass({width: ['OUTPUT.w']}), pass({when: ['OUTPUT.w', 'HOOKED.w', '>']}), pass({height: ['OUTPUT.h']})]);
  assert.deepEqual(Array.from(chain.plan(100, 50, 200, 100).steps, s => [s.pass, ...s.size]), [[0, 200, 50], [2, 200, 100]]);
  const {device, textures} = scalerDevice();
  const log = [], src = {picture: true};
  const out = (await chain.create(device)).encode(recordingPass(log), src, 100, 50, 200, 100);
  assert.deepEqual(scalerReads(log[1]).slice(1), [textures[0], {sampler: true}, src]);
  assert.deepEqual(scalerReads(log[4]).slice(1), [textures[1], {sampler: true}, textures[0]]);
  assert.equal(out.of, textures[1]);
  // Conditions and sizes are read as the player's renderer reads them: in single precision (1/3 is not above the
  // single-precision 0.3333333333), = within its relative tolerance, a size rounded to the nearest.
  const sizes = host([pass({when: ['1', '3', '/', '0.3333333333', '>']}),
    pass({when: ['OUTPUT.w', '1000000.5', '='], width: ['OUTPUT.w', '0.6', '+']})]);
  assert.deepEqual(Array.from(sizes.plan(100, 50, 1000000, 50).steps, s => [s.pass, ...s.size]), [[1, 1000001, 50]]);
  assert.throws(() => host([pass({bind: ['HOOKED', 'X1']})]).plan(100, 50, 200, 100), /pass 1 reads X1, which no pass before it made/);
  const short = await host([pass({width: ['OUTPUT.w']})]).create(scalerDevice().device);
  assert.throws(() => short.encode(recordingPass([]), src, 100, 50, 200, 100), /the passes end at 200x50, not 200x100/);
});

test('Rescale follows each fitted axis, its minimum and the device limit', async () => {
  const p = processingPage({size:[10000,10000], rect:[1500,1500], textureMost:12000, double:true,
    site:{on:true,double:'on'}, stages:['upscale','downscale'], cost:{upscale:1,downscale:1}});
  try {
    p.video.style.objectFit = 'fill';
    for (const [rect, expected] of [
      [[1429,1429], 'Browser scaling (very small picture)'], [[1430,1430], 'Downscale'],
      [[10001,10000], 'Upscale'], [[10000,10001], 'Upscale'],
      [[9999,10001], 'Browser scaling (stretched one way)'],
      [[12001,12001], 'Off · this picture is too large for this GPU'], [[10001,10000], 'Upscale']]) {
      p.state.rect = rect;
      await p.event('resize');
      assert.equal(p.report().video.stages.double, expected.startsWith('Off') ? expected : 'On · ' + expected);
    }
  } finally { p.dom.window.close(); }
});

test('Rescale follows the current picture after leaving video fullscreen at its own size', async () => {
  const p = processingPage({size:[640,360], rect:[800,450], site:{on:true,double:'on'}, double:true,
    stages:['upscale','downscale'], cost:{upscale:1}});
  try {
    await flush();
    let full = p.video;
    Object.defineProperty(p.w.document, 'fullscreenElement', {get: () => full});
    await p.frame(0);
    assert.equal(p.report().video.stages.double, 'Off · the site shows the video alone in full screen');
    p.state.rect = [640,360];
    await p.frame(1/30);
    assert.deepEqual([...p.report().video.running], []);
    full = null;
    await p.frame(2/30);
    assert.equal(p.report().video.stages.double, 'On · Not needed (1:1)');
    p.state.rect = [800,450];
    await p.frame(2/30);
    assert.deepEqual([...p.report().video.running], ['upscale']);
  } finally { p.dom.window.close(); }
});

test('the scaler timing and cache key use the same fitted dimensions in both directions', async () => {
  const p = processingPage({size:[640,360], rect:[641,361], site:{on:true,double:'on'}, double:true,
    stages:['upscale','downscale'], cost:{upscale:1,downscale:1}, slowAbove:641});
  try {
    p.video.style.objectFit = 'fill';
    await flush();
    for (let i=0; i<5; i++) await p.frame(i/30);
    for (const [width,height,stage] of [[641,361,'upscale'],[800,450,'upscale'],[639,359,'downscale'],[320,180,'downscale']]) {
      p.state.rect = [width,height];
      await p.event('resize');
      const view = p.counts.timeOptions.at(-1);
      assert.deepEqual([...view.fullSize], [width,height]);
      const dimensions = [...view.size, ...view.fullSize].join('x');
      assert.ok(Object.keys(p.local.gates).some(k => k.endsWith('|' + stage + '@' + dimensions)));
      assert.equal(p.report().video.running.includes(stage), width <= 641);
    }
    const before = p.counts.timed.length;
    p.state.rect = [641,361];
    await p.event('resize');
    assert.equal(p.counts.timed.length, before);
    assert.deepEqual([...p.report().video.running], ['upscale']);
  } finally { p.dom.window.close(); }
});

test('Rescale retimes the full fitted picture when a crop keeps the same visible size', async () => {
  const p = processingPage({size:[640,360], rect:[960,400], site:{on:true,double:'on'}, double:true,
    stages:['upscale','downscale'], cost:{upscale:1}});
  try {
    p.video.style.objectFit = 'fill';
    await p.event('resize');
    assert.deepEqual([...p.counts.timeOptions.at(-1).fullSize], [960,400]);
    p.video.style.objectFit = 'cover';
    await p.event('resize');
    const view = p.counts.timeOptions.at(-1);
    assert.deepEqual([...view.fullSize], [960,540]);
    assert.deepEqual([...view.size], [960,400]);
  } finally { p.dom.window.close(); }
});

test('Rescale places the canvas and its crop on the fitted device pixels', () => {
  const L = processingLogic();
  for (const [left, pixel] of [[1,1],[2,3],[3,4]]) {
    const fit = L.fit({x:left,y:1,width:768,height:400}, 640,360,'cover');
    const grid = L.pictureGrid(fit, 1.25);
    assert.deepEqual([grid.x*1.25,grid.y*1.25], [pixel,1]);
    assert.deepEqual([...grid.fullSize], [960,540]);
    assert.deepEqual([...grid.size], [960,500]);
    assert.equal(grid.rect.y, 20/540);
    const horizontal = L.pictureGrid(L.fit({x:left,y:1,width:700,height:432}, 640,360,'cover','100% 50%'), 1.25);
    assert.equal(horizontal.rect.x, 85/960);
  }
  const clipped = L.pictureGrid(L.fit({x:0,y:0,width:9.6,height:10.4}, 10,10,'cover','right center'), 1);
  assert.deepEqual([...clipped.size], [10,10]);
  assert.equal(clipped.rect.x, 0);
});

test('scrolling changes only the screen origin of the processed picture', () => {
  const L = processingLogic();
  for (const [dpr, height] of [[1.25,450], [1.5,451]]) {
    for (let y = 0; y < 20; y++) {
      const grid = L.pictureGrid(L.fit({x:0, y, width:800, height}, 640,360,'fill'), dpr);
      assert.deepEqual([...grid.size], [800*dpr, Math.round(height*dpr)]);
      assert.deepEqual([...grid.fullSize], [...grid.size]);
      assert.equal(Math.round(grid.y*dpr), Math.round(y*dpr));
    }
  }
});

test('a running picture draws throughout a resize that needs a new timing', async () => {
  const p = processingPage({size:[640,360], rect:[800,450], site:{on:true,double:'on'}, double:true,
    stages:['upscale','downscale'], cost:{double:1,upscale:1,downscale:1}, slowTime:300});
  try {
    await flush(1500);
    const c = p.canvas(), before = p.counts.submits;
    p.state.rect = [1120,630];
    await p.frame(0);
    assert.ok(p.counts.inflight);
    assert.equal(c.style.visibility, 'visible');
    assert.ok(p.counts.submits > before);
    await flush(1500);
    assert.deepEqual([...p.report().video.running], ['double','downscale']);
    p.state.rect = [1600,900];
    await p.frame(0.04);
    assert.ok(p.counts.inflight);
    assert.deepEqual([...p.counts.views.at(-1).rasterSize], [1120,630]);
    assert.deepEqual([...p.counts.views.at(-1).fullSize], [1600,900]);
    await flush(1500);
    assert.deepEqual([...p.report().video.running], ['double','upscale']);
    assert.deepEqual([...p.counts.views.at(-1).fullSize], [1600,900]);
  } finally { p.dom.window.close(); }
});

test('a failed Double chain keeps the source scaler after its timing succeeded', async () => {
  const p = processingPage({size:[640,360], rect:[1120,630], site:{on:true,double:'on'}, double:true,
    stages:['upscale','downscale'], cost:{double:1,upscale:1,downscale:1}});
  let creates = 0;
  p.w.LuxAcrisDouble.create = async () => {
    if (++creates > 1) throw Object.assign(new Error(), {reason:'gpu-memory'});
    return {doubles:true, encode() {}, destroy() {}};
  };
  try {
    await flush();
    assert.deepEqual([...p.report().video.running], ['upscale']);
    assert.equal(p.report().video.stages.double, 'On · Upscale (Double off · not enough GPU memory)');
  } finally { p.dom.window.close(); }
});

test('a cropped target can fit when showing the same full picture is too slow', async () => {
  for (const [width, height, steps] of [[1280,720,['double']], [960,540,['upscale']]]) {
    const p = processingPage({size:[640,360],rect:[width,height],site:{on:true,double:'on'},double:true,
      stages:['upscale','downscale'],cost:{double:1,upscale:1,downscale:1},slowAbove:720});
    try {
      p.video.style.objectFit = 'cover';
      await flush();
      for (let i=0; i<5; i++) await p.frame(i/30);
      assert.deepEqual([...p.report().video.running], []);
      p.state.rect = [720,height];
      await p.event('resize');
      assert.deepEqual([...p.report().video.running], steps);
      assert.deepEqual([...p.counts.timeOptions.at(-1).size], [720,height]);
      p.state.rect = [width,height];
      await p.event('resize');
      assert.deepEqual([...p.report().video.running], []);
    } finally { p.dom.window.close(); }
  }
});

test('Downscale times the drawn target even when a larger target passed', async () => {
  const size = [1920,1080], larger = [960,540];
  const options = {site:{on:true,double:'on'}, size, screen:[1280,720,1], stages:['downscale'], cost:{downscale:1}};
  const first = processingPage({...options, rect:larger});
  try {
    await flush();
    assert.deepEqual([...first.counts.timeOptions[0].fullSize], larger);
    const p = processingPage({...options, rect:[640,360], gates:first.local.gates});
    try {
      await flush();
      assert.deepEqual([...p.counts.timeOptions[0].fullSize], [640,360]);
      assert.deepEqual([...p.report().video.running], ['downscale']);
    } finally { p.dom.window.close(); }
  } finally { first.dom.window.close(); }
});

test('a slower smaller target rules out a larger one at the same frame interval', async () => {
  const p = processingPage({size:[640,360], rect:[800,450], stages:['deband'], cost:{deband:60}});
  try {
    await flush();
    for (let i=0; i<5; i++) await p.frame(i/30);
    assert.deepEqual([...p.report().video.running], []);
    const count = p.counts.timed.length;
    p.state.rect = [960,540];
    await p.event('resize');
    assert.deepEqual([...p.report().video.running], []);
    assert.equal(p.counts.timed.length, count);
  } finally { p.dom.window.close(); }
});

test('a failed screen estimate leaves the drawn size to be measured', async () => {
  const opts = {size:[640,360], rect:[800,450], screen:[960,540,1], stages:['deband'], cost:{deband:1}};
  const first = processingPage(opts);
  try {
    await flush();
    const [key] = Object.keys(first.local.gates);
    assert.ok(key.endsWith('@960x540'), key);
    // Deband could not be made at the screen's size: timed at the size drawn, where it may fit.
    const p = processingPage({...opts, gates:{[key.replace('@', '|failed@')]:{fail:'gpu-memory', at:Date.now()}}});
    try {
      await flush();
      assert.deepEqual([...p.counts.timeOptions[0].size], [800,450]);
      assert.deepEqual([...p.report().video.running], ['deband']);
    } finally { p.dom.window.close(); }
  } finally { first.dom.window.close(); }
});

test('Rescale with no Double threshold offers the source scaler', async () => {
  const p = processingPage({size:[640,360],rect:[704,396],site:{on:true,double:'on'},stages:['upscale'],cost:{upscale:1}});
  try {
    await flush();
    assert.equal(p.report().video.stages.double, 'On · Upscale');
  } finally { p.dom.window.close(); }
});

test('a media track button uses the current YouTube control in either location and yields to a browser ad',async t=>{
  for(const mode of ['attached','detached']) await t.test(mode,async t=>{
    const p=await endSession(t,mode);
    const buttons={}, clicked=[];
    for(const track of ['previous','next']) {
      const button=buttons[track]=p.w.document.createElement('a');
      button.className=track==='previous'?'ytp-prev-button':'ytp-next-button';
      button.getClientRects=()=>button.hidden?[]:[{}];
      button.onclick=()=>clicked.push(track);p.player.append(button);
    }
    await p.poll({mediaControls:true});
    const requests=()=>p.calls.filter(m=>m.type==='transport');
    const event=track=>({type:'playback',playId:p.host.playId,video:p.host.video,track});
    assert.deepEqual(Array.from(requests().at(-1).value),['previous','next']);
    p.deliver(event('previous'));p.deliver(event('next'));
    buttons.next.setAttribute('aria-disabled','true');p.deliver(event('next'));
    buttons.previous.hidden=true;p.deliver(event('previous'));
    await p.tick();
    assert.deepEqual(Array.from(requests().at(-1).value),[]);
    buttons.next.removeAttribute('aria-disabled');
    buttons.next.style.visibility='hidden';
    await p.tick();assert.deepEqual(Array.from(requests().at(-1).value),[]);
    buttons.next.style.visibility='';
    buttons.next.hidden=true;
    buttons.next.setAttribute('href',new URL(URL_B).pathname+new URL(URL_B).search);
    await p.tick();
    assert.deepEqual(Array.from(requests().at(-1).value),['next']);
    p.deliver(event('next'));
    p.deliver({...event('next'),playId:'b'.repeat(32)});
    await p.poll({ended:true});
    p.player.classList.add('ad-showing');await settle();
    assert.equal(requests().at(-1).value,null);
    p.deliver(event('next'));
    assert.deepEqual(clicked,['previous','next','next']);
  });
});

test('media ownership follows the connected visit and survives closing a detached tab',async()=>{
  for(const firefox of [false,true]) {
    const b=background({firefox}), video='aqz-KE-bpKQ', playId='a'.repeat(32);
    b.setResponse({ok:true,mediaControls:true,video,playId,mode:'detached'});
    if(firefox) {
      const reading={type:'audibility',video};
      assert.equal((await b.send(reading,1,URL_A,0,{url:URL_A,audible:true})).audible,true);
      assert.equal((await b.send(reading,1,URL_B,0,{url:URL_B,audible:true})).audible,false);
      assert.equal(b.messages.length,0);
    }
    const opened=await b.send({type:'connect',url:URL_A},1,URL_A,0,{incognito:true,mutedInfo:{muted:true}});
    assert.equal('privateMedia' in opened,false);
    assert.equal(opened.tabMedia,false);
    const tab={url:URL_A,mutedInfo:{muted:false}};
    assert.equal((await b.send({type:'status'},1,URL_A,0,tab)).tabMedia,true);
    b.tabUpdated(1,{audible:true},{...tab,id:1});
    if(firefox) {
      assert.deepEqual(JSON.parse(JSON.stringify(b.released)),[[1,{type:'audible',video}]]);
      const status=async(url,audible)=>(await b.send({type:'status'},1,url,0,{url,audible})).audible;
      assert.equal(await status(URL_A,true),true);
      assert.equal(await status(URL_B,true),false);
      assert.equal(await status(URL_A,false),false);
    }
    const claim={type:'transport',value:['next'],video,playId};
    for(const [msg,id] of [[{...claim,playId:'b'.repeat(32)},1],[claim,2]])
      assert.equal((await b.send(msg,id)).ok,false);
    assert.equal(b.messages.some(m=>m.action==='transport'),false);
    assert.equal((await b.send(claim,1,URL_B)).ok,false);
    assert.equal((await b.send(claim,1,'https://www.youtube.com/')).ok,false);
    await b.send(claim);
    assert.deepEqual(Array.from(b.messages.at(-1).value),['next']);
    b.tabRemoved(1);
    await b.send({type:'session'});
    assert.deepEqual(Array.from(b.messages.at(-1).value),[]);
    assert.equal(b.storage.ownerTab,undefined);
    b.setResponse({ok:true,mediaControls:true,video,playId,mode:'attached'});
    await b.send({type:'connect',url:URL_A},1,URL_A,0,{incognito:false});
    b.tabUpdated(1,{status:'loading'},{id:1});
    await b.send({type:'session'});
    assert.equal(b.messages.at(-1).action,'release');
  }
});

test('the tab forwards media actions and restores the latest site settings on handback',async t=>{
  for(const handback of ['release','pagehide','ad','successor','unload','unload preview','window']) await t.test(handback,async t=>{
    const privateMedia=handback==='pagehide';
    const actions=new Map(), sitePlay=()=>{}, newPause=()=>{}, siteNext=()=>{},clicked=[];
    let rep,revoked=false,checkConnection;
    let userState='none',metadata={title:'Site title',artist:'Channel',artwork:[{src:'cover'}]},main;
    const originalMetadata=metadata;
    let position;const seeks=['seekto','seekbackward','seekforward'];const siteSeek=()=>{};
    const nativeSession={
      setActionHandler(action,handler){
        if(action==='unsupported') throw TypeError('unsupported action');
        actions.set(action,handler);
      },
      setPositionState(value){position=value;},
      get playbackState(){return userState;},set playbackState(value){userState=value;},
      get metadata(){return metadata;},set metadata(value){metadata=value;}
    };
    const p=page(URL_A,{before(w){
      w.URL.createObjectURL=()=> 'blob:local';w.URL.revokeObjectURL=()=>{revoked=true;};
      w.Audio=class {
        constructor(){rep=this;this.paused=true;}
        async play(){this.paused=false;}
        pause(){this.paused=true;}
        remove(){}removeAttribute(){}
        load(){this.pause();}
      };
      main=Object.create(nativeSession);
      Object.defineProperty(w.navigator,'mediaSession',{value:main,configurable:true});
      w.MediaMetadata=class {constructor(values){Object.assign(this,values);}};
      const interval=w.setInterval;
      w.setInterval=(callback,delay)=>{if(delay===1000) {checkConnection=callback;return 2;}return interval(callback,delay);};
      w.eval(read('media-session.js'));
      for(const name of seeks) main.setActionHandler(name,siteSeek);
      main.setPositionState({duration:600,position:30});main.playbackState='playing';
      main.setActionHandler('play',sitePlay);
      main.setActionHandler('nexttrack',siteNext);
      Object.defineProperty(w.navigator,'mediaSession',{value:Object.create(nativeSession)});
    }});
    t.after(()=>p.w.close());await settle();
    Object.defineProperty(p.video,'played',{value:{length:1}});
    const button=p.w.document.createElement('button');button.className='ytp-next-button';
    button.getClientRects=()=>[{}];button.onclick=()=>clicked.push('next');
    p.w.document.querySelector('#movie_player').append(button);
    const host={ok:true,mediaControls:true,tabMedia:true,position:42,duration:privateMedia?0:200,speed:1.5,mediaTitle:privateMedia?'Private video':'Public title',loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),paused:false};
    p.setHook(msg=>({...host}));p.el('connect').click();await settle();
    assert.equal(userState,'playing');
    assert.equal(p.calls.filter(m=>m.type==='transport').at(-1).value,null);
    assert.equal(rep.paused,false);
    assert.deepEqual({...metadata},{title:host.mediaTitle});
    if(privateMedia) {
      assert.equal(main.metadata,originalMetadata);
      main.metadata.title='Changed site title';
      assert.equal(metadata.title,'Private video');
    }
    assert.deepEqual({...position},{duration:privateMedia?Infinity:200,position:42,playbackRate:1.5});
    for(const name of [...seeks,'stop']) {
      const owned=actions.get(name);
      assert.equal(typeof owned,'function');assert.notEqual(owned,siteSeek);
      main.setActionHandler(name,siteSeek);assert.equal(actions.get(name),owned);
    }
    const before=p.calls.length;
    host.position+=10;await p.tick();await settle();
    assert.equal(position.position,host.position);
    assert.ok(!p.calls.slice(before).some(m=>m.type==='seek'));
    assert.throws(()=>main.setActionHandler('unsupported',siteSeek),/unsupported action/);
    main.setPositionState({duration:800,position:80});assert.equal(position.duration,privateMedia?Infinity:200);
    const latest={title:'Next title',artist:'Next channel',artwork:[{src:'next cover'}]};
    main.metadata=latest;
    assert.equal(metadata.title,host.mediaTitle);
    if(privateMedia) main.playbackState='paused';
    main.setActionHandler('pause',newPause);
    assert.equal(userState,'playing');
    actions.get('pause')();await settle();assert.equal(userState,'paused');assert.equal(rep.paused,true);
    actions.get('play')();await settle();
    assert.equal(rep.paused,false);
    assert.deepEqual(p.calls.filter(m=>m.type==='mediaPause').map(m=>[m.playId,m.video,m.value]),
      [[host.playId,host.video,true],[host.playId,host.video,false]]);
    actions.get('nexttrack')();
    button.disabled=true;actions.get('nexttrack')();
    assert.deepEqual(clicked,['next']);
    await p.tick();assert.equal(actions.get('nexttrack'),null);
    if(handback==='window') {
      host.tabMedia=false;
      p.w.Date.now=()=>Date.now()+2000;
      await p.tick();await settle();
      assert.equal(metadata,null);assert.equal(position,undefined);assert.equal(userState,'none');
      assert.deepEqual(Array.from(p.calls.filter(m=>m.type==='transport').at(-1).value),[]);
      assert.notEqual(actions.get('play'),sitePlay);
      const n=p.calls.length;actions.get('play')();actions.get('seekto')({seekTime:73});
      assert.ok(!p.calls.slice(n).some(m=>['pause','mediaPause','seek','mediaSeek'].includes(m.type)));
      p.el('back').click();await settle();
      assert.equal(actions.get('play'),sitePlay);assert.equal(metadata,latest);
      return;
    }
    if(handback.startsWith('unload')) {
      checkConnection();assert.equal(metadata.title,host.mediaTitle);
      const lastPosition=position.position;
      await p.video.play();
      const preview=handback==='unload preview';
      if(preview) Object.defineProperty(p.video,'currentSrc',{value:'blob:preview'});
      p.video.currentTime=7;
      delete p.w.chrome.runtime.id;
      checkConnection();
      assert.equal(actions.get('play'),sitePlay);assert.equal(actions.get('pause'),newPause);
      assert.equal(metadata,latest);assert.equal(p.video.currentTime,preview?7:lastPosition);
      assert.equal(p.video.paused,!preview);
      return;
    }
    if(handback==='pagehide') {
      p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide'));
      assert.deepEqual(Array.from(p.calls.filter(m=>m.type==='transport').at(-1).value),[]);
    }
    else if(handback==='release') p.el('back').click();
    else {
      p.deliver({type:'playback',playId:host.playId,video:host.video,end:'finished',position:host.duration});
      if(handback==='ad') p.w.document.querySelector('#movie_player').classList.add('ad-showing');
      else p.w.history.pushState({},'',URL_B);
      await p.tick();
    }
    await settle();
    assert.equal(actions.get('play'),sitePlay);assert.equal(actions.get('pause'),newPause);
    assert.equal(actions.get('nexttrack'),siteNext);
    assert.equal(metadata,latest);assert.equal(userState,privateMedia?'paused':'playing');
    assert.deepEqual({...position},{duration:800,position:80});
    for(const name of seeks) assert.equal(actions.get(name),siteSeek);
    assert.ok(revoked);assert.ok(rep.paused);
  });
});
test('a refused silent start uses the window unless the document has played YouTube with sound',async t=>{
  for(const mode of ['muted tab','fresh','played']) await t.test(mode,async t=>{
    const tabMedia=mode!=='muted tab';
    let attempts=0;
    const p=page(URL_A,{before(w){
      Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(){}}});
      w.URL.createObjectURL=()=> 'blob:local';w.URL.revokeObjectURL=()=>{};
      w.Audio=class {async play(){attempts++;throw Error('blocked');}remove(){}removeAttribute(){}load(){}};
    }});
    t.after(()=>p.w.close());await settle();
    if(mode==='played') p.video.dispatchEvent(new p.w.Event('playing'));
    p.video.pause();
    const host={ok:true,mediaControls:true,tabMedia,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),paused:true};
    p.setHook(()=>({...host}));p.el('connect').click();await settle();
    assert.equal(attempts,Number(tabMedia));
    if(mode!=='played') assert.deepEqual(Array.from(p.calls.filter(m=>m.type==='transport').at(-1).value),[]);
    else assert.ok(!p.calls.some(m=>m.type==='transport' && Array.isArray(m.value)));
    assert.equal(p.calls.some(m=>m.type==='disconnect'),mode==='played');
    await p.tick();await settle();
    assert.equal(attempts,Number(tabMedia));
  });
});

test('the connected tab follows from a video through YouTube Home to the next selection',async t=>{
  for(const mode of ['attached','detached']) await t.test(mode,async t=>{
    const b=background(),first='aqz-KE-bpKQ',second='Ab3_dE5-gH7';
    const host={ok:true,loaded:true,video:first,playId:'a'.repeat(32),mode,mediaControls:true,position:30,duration:100,speed:1,paused:true,
      steps:true};
    b.setResponse(host);
    let now=10000;const handlers=new Map();
    const p=page(URL_A,{before:w=>{
      w.Date.now=()=>now;
      Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(name,handler){handlers.set(name,handler);}}});
      w.URL.createObjectURL=()=> 'blob:local';w.URL.revokeObjectURL=()=>{};
      w.Audio=class {async play(){this.paused=false;}pause(){this.paused=true;}remove(){}removeAttribute(){}load(){}};
    }});
    t.after(()=>p.w.close());
    p.setHook(msg=>b.send(msg,1,p.w.location.href,0,{url:p.w.location.href}));
    async function navigate(url) {
      p.w.history.pushState({},'',url);b.tabUpdated(1,{url},{id:1,url});
      now+=1200;await p.tick();await settle();await settle();
    }
    await settle();p.el('connect').click();await settle();await settle();
    assert.equal(b.storage.ownerTab,1);
    // Home is still the same document. Its controller still holds the old video.
    assert.equal(b.messages.filter(m=>m.action==='transport').at(-1).value,null);
    const original=p.w.document.getElementById('luxacris-media-audio');
    const beforeNavigation=p.calls.length;
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-start'));
    handlers.get('pause')();await settle();
    assert.ok(p.calls.slice(beforeNavigation).some(m=>m.type==='mediaPause'));
    assert.equal(p.w.document.getElementById('luxacris-media-audio'),original);
    await navigate('https://www.youtube.com/');
    p.w.document.dispatchEvent(new p.w.Event('yt-navigate-finish'));await settle();
    assert.equal(b.storage.ownerTab,1);assert.equal(b.messages.some(m=>m.action==='release'),false);
    assert.equal(b.messages.filter(m=>m.action==='transport').at(-1).value,null);
    await p.video.play();await p.tick();assert.ok(p.video.paused);
    Object.defineProperty(p.video,'currentSrc',{value:'blob:home-preview'});
    await p.video.play();await p.tick();assert.equal(p.video.paused,false);
    const media={type:'mediaPause',playId:host.playId,video:first,value:false};
    for(const bad of [{...media,playId:'wrong'},{...media,video:second}])
      assert.equal((await b.send(bad,1,p.w.location.href)).ok,false);
    assert.equal((await b.send(media,1,URL_B)).ok,false);
    const before=b.messages.length;
    handlers.get('play')();await settle();await settle();
    handlers.get('pause')();await settle();await settle();
    assert.deepEqual(b.messages.slice(before).filter(m=>m.action==='pause').map(m=>[m.video,m.value]),
      [[first,false],[first,true]]);
    const heldTime=p.video.currentTime;
    handlers.get('seekto')({seekTime:41});await settle();
    handlers.get('seekforward')({seekOffset:7});await settle();
    handlers.get('seekbackward')({});await settle();
    handlers.get('seekforward')({seekOffset:200});await settle();
    handlers.get('seekbackward')({seekOffset:200});await settle();
    assert.deepEqual(b.messages.slice(before).filter(m=>/^seek/.test(m.action)).map(m=>[m.action,m.video,m.value]),
      [['seek',first,41],['seekBy',first,7],['seekBy',first,-5],['seekBy',first,200],['seekBy',first,-200]]);
    // A player that takes no steps (no `steps` in its status) gets a time from the page's clock.
    const {steps:_steps,...older}=host;b.setResponse(older);now+=1200;await p.tick();await settle();
    const beforeOlder=b.messages.length;
    handlers.get('seekforward')({});await settle();
    assert.deepEqual(b.messages.slice(beforeOlder).filter(m=>/^seek/.test(m.action)).map(m=>[m.action,m.value]),
      [['seek',35]]);
    const beforeStop=b.messages.length;
    handlers.get('stop')();await settle();
    assert.deepEqual(b.messages.slice(beforeStop).filter(m=>m.action==='pause').at(-1).value,true);
    assert.equal(p.video.currentTime,heldTime);
    b.setResponse({...host,video:second,playId:'b'.repeat(32)});
    await navigate(URL_B);
    assert.deepEqual(b.messages.filter(m=>m.action==='open').map(m=>m.url),[URL_A,URL_B]);
    assert.equal(b.storage.ownerVideo,second);
  });
});


test('a refused Audio.play() on resume releases the desktop before restoring the site session',async t=>{
  let audio, revoked=0;
  const p=page(URL_A,{before(w){
    Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(){}}});
    w.URL.createObjectURL=()=> 'blob:local';w.URL.revokeObjectURL=()=>revoked++;
    w.Audio=class {
      constructor(){audio=this;this.paused=true;this.started=false;}
      async play(){if(this.started) throw Error('blocked');this.started=true;this.paused=false;}
      pause(){this.paused=true;}remove(){}removeAttribute(){}load(){this.paused=true;}
    };
  }});
  t.after(()=>p.w.close());await settle();
  const host={ok:true,mediaControls:true,tabMedia:true,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),paused:true};
  p.setHook(msg=>{
    if(msg.type==='pause') host.paused=msg.value;
    return {...host};
  });
  p.video.dispatchEvent(new p.w.Event('playing'));
  p.el('connect').click();await settle();
  assert.ok(audio.started && audio.paused);
  assert.equal(p.calls.filter(m=>m.type==='transport').at(-1).value,null);
  p.w.document.querySelector('.ytp-play-button').click();await settle();
  assert.equal(host.paused,false);
  assert.ok(!p.calls.some(m=>m.type==='transport' && Array.isArray(m.value)));
  assert.equal(revoked,1);assert.ok(p.calls.some(m=>m.type==='disconnect'));
});

test('the page controls playback while the native notification socket reconnects',async t=>{
  let now=10000, created=0;
  const p=page(URL_A,{before(w){
    w.Date.now=()=>now;
    Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(){}}});
    w.URL.createObjectURL=()=> 'blob:local';w.URL.revokeObjectURL=()=>{};
    w.Audio=class {constructor(){created++;}async play(){this.paused=false;}pause(){}remove(){}removeAttribute(){}load(){}};
  }});
  t.after(()=>p.w.close());await settle();
  const host={ok:true,mediaControls:true,tabMedia:true,mediaWatching:false,mediaButtons:[],loaded:true,
    video:'aqz-KE-bpKQ',playId:'a'.repeat(32),paused:false};
  p.setHook(m=>{if(m.type==='transport') host.mediaButtons=m.value;return {...host};});
  const poll=async()=>{now+=1500;await p.tick();await settle();};
  p.el('connect').click();await settle();
  assert.equal(created,1);assert.equal(host.mediaButtons,null);
  host.mediaWatching=true;await poll();assert.equal(created,1);assert.equal(host.mediaButtons,null);
  // A new native watcher may already be connected when the next status reaches the page.
  host.mediaButtons=[];await poll();assert.equal(host.mediaButtons,null);
  assert.equal(created,1);
});

test('a pending silent start publishes neither a browser claim nor a window claim',async t=>{
  let start,sets=0;
  const p=page(URL_A,{before(w){
    w.URL.createObjectURL=()=> 'blob:silent';w.URL.revokeObjectURL=()=>{};
    Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(){sets++;}}});
    w.Audio=class {play(){return new Promise(resolve=>{start=resolve;});}pause(){}remove(){}removeAttribute(){}load(){}};
  }});
  t.after(()=>p.w.close());await settle();
  p.setHook(()=>({ok:true,tabMedia:true,mediaControls:true,loaded:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32)}));
  p.el('connect').click();await settle();
  assert.ok(start);assert.equal(sets,0);assert.ok(!p.calls.some(m=>m.type==='transport'));
  start();await settle();
  assert.ok(sets>0);assert.equal(p.calls.find(m=>m.type==='transport').value,null);
});

test('Firefox matches a sound report to this document and media before handing off',async t=>{
  for(const evidence of ['reply','event','early','after pause','already audible','muted element','other video','changed source','pagehide']) await t.test(evidence,async t=>{
    const p=page(URL_A,{firefox:true,before(w){
      Object.defineProperty(w.navigator,'mediaSession',{value:{setActionHandler(){}}});
      w.URL.createObjectURL=()=> 'blob:silent';w.URL.revokeObjectURL=()=>{};
      w.Audio=class {async play(){this.paused=false;}pause(){}remove(){}removeAttribute(){}load(){}};
    }});
    const video='aqz-KE-bpKQ';
    if(evidence==='early') p.deliver({type:'audible',video});
    if(evidence==='already audible') {
      p.setHook(m=>m.type==='audibility' ? {audible:true} : {ok:true,active:false});
      p.video.dispatchEvent(new p.w.Event('playing'));
    }
    t.after(()=>p.w.close());await settle();
    Object.defineProperty(p.video,'played',{value:{length:1}});
    if(evidence==='muted element') p.video.muted=true;
    if(evidence==='after pause') {
      p.video.dispatchEvent(new p.w.Event('playing'));p.video.pause();
    }
    if(!['changed source','already audible','early'].includes(evidence))
      p.deliver({type:'audible',video:evidence==='other video' || evidence==='reply' ? 'Ab3_dE5-gH7' : video});
    if(evidence==='pagehide') {
      p.w.dispatchEvent(new p.w.PageTransitionEvent('pagehide'));
      p.w.dispatchEvent(new p.w.PageTransitionEvent('pageshow',{persisted:true}));await settle();
    }
    p.setHook(msg=>{
      if(msg.type==='connect' && evidence==='changed source')
        Object.defineProperty(p.video,'currentSrc',{value:'blob:another'});
      return {ok:true,tabMedia:false,audible:['reply','changed source'].includes(evidence),mediaControls:true,
        loaded:true,video,playId:'a'.repeat(32)};
    });
    p.el('connect').click();await settle();
    const claim=p.calls.filter(m=>m.type==='transport').at(-1);
    assert.equal(claim.value===null,['event','reply','early','after pause','already audible'].includes(evidence));
  });
});

// Brightness, Contrast and Saturation: live sliders (picture_rows' 'live'), each step on the picture while dragged.
test('a live slider shows each step on the picture while dragged and keeps nothing until the pick',async()=>{
  const p=modelPage(MODEL);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Brightness and colour').click();await settle();
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Brightness and colour');
  const brightness=MODEL.levels.rows.find(r=>r.title==='Brightness');
  assert.ok(brightness.live);
  const at=title=>String(brightness.steps.findIndex(s=>s.title===title));
  const range=()=>rowNamed(d,'Brightness').querySelector('.luxacris-step-range');
  const previews=()=>p.calls.filter(m=>m.type==='preview').map(m=>JSON.parse(JSON.stringify(m.value)));
  const move=title=>{range().value=at(title);range().dispatchEvent(new p.w.Event('input',{bubbles:true}));};
  range().dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  move('+5');move('+5');move('0');          // the same step once; back on the step in effect
  p.w.dispatchEvent(new p.w.Event('pointerup'));await settle();
  assert.deepEqual(previews(),[{brightness:5},{}]);
  assert.ok(!p.calls.some(m=>m.type==='picture'),'nothing kept while dragged');
  // the drag cancelled away from the step in effect: no pick, the preview taken back
  range().dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  move('\u22123');
  p.w.dispatchEvent(new p.w.Event('pointercancel'));await settle();
  assert.deepEqual(previews(),[{brightness:5},{},{brightness:-3},{}]);
  p.dom.window.close();
});

test('a slider pick keeps the open page where it was scrolled',async()=>{
  const p=modelPage(MODEL);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Brightness and colour').click();await settle();
  const menu=d.querySelector('.luxacris-menu');
  let top=0;Object.defineProperty(menu,'scrollTop',{get:()=>top,set:v=>{top=v;},configurable:true});
  menu.scrollTop=200;
  const saturation=MODEL.levels.rows.find(r=>r.title==='Saturation');
  const range=rowNamed(d,'Saturation').querySelector('.luxacris-step-range');
  range.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  range.value=String(saturation.steps.findIndex(s=>s.title==='60 %'));
  range.dispatchEvent(new p.w.Event('input',{bubbles:true}));
  p.w.dispatchEvent(new p.w.Event('pointerup'));
  range.dispatchEvent(new p.w.Event('change',{bubbles:true}));
  await settle();await settle();await settle();
  assert.deepEqual(p.calls.findLast(m=>m.type==='picture').value,{saturation:60});
  assert.equal(d.querySelector('.luxacris-menu .luxacris-name').textContent,'Brightness and colour');
  assert.equal(menu.scrollTop,200,'the page keeps its scroll');
  p.dom.window.close();
});

// A drag in the in-page menu: one owner, tied to its menu and its video (player-controls.js startDrag).
async function levelsPage() {
  const p=modelPage(MODEL);await settle();p.el('connect').click();await settle();
  const d=p.w.document;
  await openPost(d);rowNamed(d,'Brightness and colour').click();await settle();
  const brightness=MODEL.levels.rows.find(r=>r.title==='Brightness');
  const at=title=>String(brightness.steps.findIndex(s=>s.title===title));
  const range=rowNamed(d,'Brightness').querySelector('.luxacris-step-range');
  const event=(type,init)=>new p.w.Event(type,{bubbles:true,...init});
  return {p,d,range,
    press:(init)=>range.dispatchEvent(event('pointerdown',init)),
    move:(title,page=false)=>{range.value=at(title);const e=event('input');range.dispatchEvent(page?p.fromPage(e):e);},
    // let go over `title`: the release, then the range's own change event where its value moved
    release:title=>{range.value=at(title);p.w.dispatchEvent(new p.w.Event('pointerup'));
      if(title!=='0') range.dispatchEvent(event('change'));},
    previews:()=>p.calls.filter(m=>m.type==='preview').map(m=>JSON.parse(JSON.stringify(m.value))),
    picks:()=>p.calls.filter(m=>m.type==='picture').map(m=>JSON.parse(JSON.stringify(m.value)))};
}

for(const end of ['release on the step in effect','pointer cancelled','Escape','the menu closed','the menu drawn again',
                  'the window lost','another video'])
  test(`an in-page drag ends without saving: ${end}`,async()=>{
    const {p,d,range,press,move,release,previews,picks}=await levelsPage();
    press();move('+5');await settle();
    if(end==='release on the step in effect') {move('0');release('0');}
    else if(end==='pointer cancelled') p.w.dispatchEvent(new p.w.Event('pointercancel'));
    else if(end==='Escape') d.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
    else if(end==='the menu closed') d.body.dispatchEvent(new p.w.MouseEvent('click',{bubbles:true}));
    else if(end==='the menu drawn again') d.querySelector('.luxacris-chapter-button').click();
    else if(end==='the window lost') p.w.dispatchEvent(new p.w.Event('blur'));
    else {p.w.history.pushState({},'','/watch?v=Ab3_dE5-gH7');move('+10');}
    if(end!=='release on the step in effect') release('+10');      // its release picks nothing
    await settle();await settle();
    // another video: the page has no player state for the drag's any more (content.js sends nothing for it); the
    // tab's new address ends it on the player (background.js dragLeft)
    assert.deepEqual(previews(),end==='another video' ? [{brightness:5}] : [{brightness:5},{}]);
    assert.deepEqual(picks(),[],'nothing kept');
    assert.ok(range.value===String(MODEL.levels.rows[0].steps.findIndex(s=>s.checked)) || !range.isConnected);
    move('+5');await settle();                     // the drag is over: a later step of its handle shows nothing
    assert.equal(previews().length,end==='another video' ? 1 : 2);
    p.dom.window.close();
  });

test('an in-page drag sends one step at a time: the newest waits, and its end or a pick goes first',async()=>{
  for(const finish of ['pick','end']) {
    const {p,d,press,move,release,previews,picks}=await levelsPage();
    const held=[];
    const reply={ok:true,loaded:true,loading:false,video:'aqz-KE-bpKQ',position:42,duration:100,paused:false,speed:1,
      compare:false,picture:{artifacts:true,deband:true},pictureSummary:'Restore · Deband',menu:MODEL};
    p.setHook(m=>m.type==='preview' ? new Promise(r=>held.push(()=>r({...reply}))) : {...reply});
    press();move('+5');move('+10');move('+15');await settle();
    assert.deepEqual(previews(),[{brightness:5}],'one in flight');
    held.shift()();await settle();
    assert.deepEqual(previews(),[{brightness:5},{brightness:15}],'the newest step only');
    move('+20');await settle();
    if(finish==='pick') {
      release('+20');await settle();
      assert.deepEqual(picks(),[{brightness:20}],'the pick goes at once');
      held.shift()();await settle();await settle();
      assert.deepEqual(previews(),[{brightness:5},{brightness:15}],'the waiting step dropped');
    } else {
      d.body.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
      held.shift()();await settle();await settle();
      assert.deepEqual(previews(),[{brightness:5},{brightness:15},{}],'the end in place of the waiting step');
      assert.deepEqual(picks(),[]);
    }
    p.dom.window.close();
  }
});

test("only the user's own input drags a slider: a page script's shows nothing",async()=>{
  const {p,range,move,previews}=await levelsPage();
  range.dispatchEvent(p.fromPage(new p.w.Event('pointerdown',{bubbles:true})));
  move('+5');await settle();
  assert.deepEqual(previews(),[],'no drag from a page script\'s press');
  range.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true}));
  move('+5',true);await settle();
  assert.deepEqual(previews(),[],'a page script\'s step shows nothing');
  move('+5');await settle();
  assert.deepEqual(previews(),[{brightness:5}]);
  p.dom.window.close();
});

test('a page that goes under a held slider ends its drag on the player',async()=>{
  for(const gone of ['tab closed','another address','reloaded','picked first']) {
    const b=background();
    b.setResponse({ok:true,video:'aqz-KE-bpKQ',playId:'a'.repeat(32),mode:'detached'});
    await b.send({type:'connect',url:URL_A},1,URL_A,0,{incognito:false});
    await b.send({type:'preview',video:'aqz-KE-bpKQ',value:{brightness:5}});
    if(gone==='picked first') await b.send({type:'picture',video:'aqz-KE-bpKQ',value:{brightness:5}});
    const before=b.messages.length;
    if(gone==='tab closed') b.tabRemoved(1);
    else if(gone==='another address') b.tabUpdated(1,{url:URL_B},{id:1,url:URL_B});
    else b.tabUpdated(1,{status:'loading'},{id:1,url:URL_A});
    await b.send({type:'session'});
    const ends=b.messages.slice(before).filter(m=>m.action==='preview');
    assert.deepEqual(ends.map(m=>[m.video,JSON.parse(JSON.stringify(m.value))]),
                     gone==='picked first' ? [] : [['aqz-KE-bpKQ',{}]],gone);
    b.tabUpdated(1,{url:URL_A},{id:1,url:URL_A});await b.send({type:'session'});
    assert.equal(b.messages.slice(before).filter(m=>m.action==='preview').length,ends.length,'once');
  }
});

// While YouTube's own playback holds the page after the desktop video's end (an ad), no notice: the page's ownership,
// not the desktop video's end, decides.
test('the page\'s notice waits while YouTube plays an ad after the desktop video\'s end',async t=>{
  // A desktop session at its end (endSession's), the note's 5-second timer run when the test says.
  let now=10000;const later=[];
  const p=page(URL_A,{before:w=>{
    w.Date.now=()=>now;
    const timeout=w.setTimeout.bind(w),clear=w.clearTimeout.bind(w);
    w.setTimeout=(fn,ms)=>ms===5000 ? (later.push(fn),1e6+later.length) : timeout(fn,ms);
    w.clearTimeout=id=>id>1e6 ? (later[id-1e6-1]=null) : clear(id);
  }});
  t.after(()=>p.w.close());await settle();
  const host={ok:true,loaded:true,video:'aqz-KE-bpKQ',duration:104,position:103.9,paused:true,ended:false,speed:1,
    mode:'attached',volume:42,playId:'a'.repeat(32),release:NOTICE};
  p.setHook(()=>({...host}));
  p.el('connect').click();await settle();
  const play=p.video.play;
  p.video.play=async()=>{await play();p.video.dispatchEvent(new p.w.Event('play'));};
  const poll=async changes=>{Object.assign(host,changes);host.end=host.ended?'finished':'';now+=1200;await p.tick();await settle();};
  const fiveSeconds=()=>later.splice(0).forEach(fn=>fn && fn());
  const note=()=>{const n=p.el('note');return n.hidden ? null : [n.dataset.kind,n.querySelector('.luxacris-note-text')?.textContent ?? n.textContent];};
  await poll({ended:true});
  p.video.pause();p.video.dispatchEvent(new p.w.Event('ended'));await poll({});
  fiveSeconds();await poll({});
  assert.deepEqual(note(),['notice','A new version is out.'],'the desktop video ended: nothing plays');
  p.w.document.querySelector('#movie_player').classList.add('ad-showing');await p.video.play();await poll({});
  assert.equal(p.playing(),true);
  fiveSeconds();await poll({});
  assert.equal(note(),null,'YouTube\'s ad plays');
});
