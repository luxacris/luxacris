// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// YouTube's world, before its scripts. The Media Session API has no getter for action handlers.
(() => {
  const session=navigator.mediaSession;
  if(!session) return;
  const register=session.setActionHandler.bind(session);
  const position=session.setPositionState.bind(session);
  const prototype=Object.getPrototypeOf(session);
  const state=Object.getOwnPropertyDescriptor(prototype,'playbackState');
  const media=Object.getOwnPropertyDescriptor(prototype,'metadata');
  const site=new Map();
  let desktop=null, siteState, siteMetadata, sitePosition;
  session.setActionHandler=function(action,handler) {
    if(!desktop) register(action,handler);
    else if(action!=='play' && action!=='pause' && !desktop.tracks.some(track=>action===track+'track'))
      register(action,null);  // preserve the browser's unsupported-action exception
    site.set(action,handler);
  };
  session.setPositionState=function(value) {
    if(!desktop) position(value);
    sitePosition=value && {...value};
  };
  Object.defineProperties(session,{
    playbackState:{configurable:true,get:()=>state.get.call(session),set:value=>{
      if(desktop) siteState=value;
      else state.set.call(session,value);
    }},
    metadata:{configurable:true,get:()=>desktop ? siteMetadata : media.get.call(session),set:value=>{
      if(desktop) siteMetadata=value;
      else media.set.call(session,value);
    }}
  });
  document.addEventListener('luxacris-media-owner',event=>{
    const next=event.detail ? JSON.parse(event.detail) : null;
    if(next) {
      if(!desktop) {
        siteState=session.playbackState;
        siteMetadata=session.metadata;
        for(const action of site.keys()) register(action,null);
      } else {
        for(const track of desktop.tracks) if(!next.tracks.includes(track)) register(track+'track',null);
      }
      if(next.title!==desktop?.title) media.set.call(session,new MediaMetadata({title:next.title}));
      state.set.call(session,next.playback);
      const duration=next.duration>0 ? next.duration : Infinity;
      position({duration,playbackRate:next.speed,position:Math.min(duration,Math.max(0,next.position))});
    } else if(desktop) {
      for(const action of ['play','pause',...desktop.tracks.map(track=>track+'track')]) register(action,null);
      for(const [action,handler] of site) register(action,handler);
      media.set.call(session,siteMetadata);
      state.set.call(session,siteState);
      position(sitePosition);
      siteMetadata=null;
    }
    desktop=next;
  });
})();
