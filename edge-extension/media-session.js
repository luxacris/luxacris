// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// YouTube's world, before its scripts. The Media Session API has no getter for action handlers.
(() => {
  const session=navigator.mediaSession;
  if(!session) return;
  const register=session.setActionHandler.bind(session);
  const site=new Map();
  let owned=new Set(), playback=null, metadata=null, connected=false;
  session.setActionHandler=function(action,handler) {
    if(['play','pause','previoustrack','nexttrack'].includes(action)) site.set(action,handler);
    if(!owned.has(action)) register(action,handler);
  };
  // YouTube can update either property while its video is held. Save its latest value
  // for handback. The isolated script supplies the same title the window would publish.
  const prototype=Object.getPrototypeOf(session);
  const state=Object.getOwnPropertyDescriptor(prototype,'playbackState');
  const media=Object.getOwnPropertyDescriptor(prototype,'metadata');
  Object.defineProperties(session,{
    playbackState:{configurable:true,get:()=>state.get.call(session),set:value=>{
      if(owned.size) playback=value;
      else state.set.call(session,value);
    }},
    metadata:{configurable:true,get:()=>connected ? metadata : media.get.call(session),set:value=>{
      if(connected) metadata=value;
      else media.set.call(session,value);
    }}
  });
  document.addEventListener('luxacris-media-owner',event=>{
    const settings=event.detail ? JSON.parse(event.detail) : null;
    const actions=new Set(settings?.playback ? ['play','pause',...settings.tracks.map(track=>track+'track')] : []);
    if(!owned.size && actions.size) playback=session.playbackState;
    for(const action of owned) if(!actions.has(action)) register(action,site.get(action) || null);
    if(settings && !connected) metadata=session.metadata;
    if(!settings && connected) {
      media.set.call(session,metadata);
      metadata=null;
    }
    connected=!!settings;
    if(actions.size || owned.size) state.set.call(session,actions.size ? settings.playback : playback);
    owned=actions;
  });
})();
