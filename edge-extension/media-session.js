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
  // Clearing a seek handler restores the browser's default seek on the held element.
  // The desktop session offers no seek or stop. Consume those actions while it owns playback.
  const ignored=['seekto','seekbackward','seekforward','stop'];
  const ignore=()=>{};
  const site=new Map();
  let desktop=null, siteState, siteMetadata, sitePosition;
  session.setActionHandler=function(action,handler) {
    if(!desktop) register(action,handler);
    else if(action!=='play' && action!=='pause' && !ignored.includes(action) && !desktop.tracks.some(track=>action===track+'track'))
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
  let connectionCheck, heldVideo, heldSource;
  function checkConnection() {
    if(!document.dispatchEvent(new Event('luxacris-media-connected',{cancelable:true}))) return;
    // The extension was unloaded. Its isolated handlers cannot be called again.
    const last=desktop, video=heldVideo, source=heldSource;
    publish(null);
    const audio=document.getElementById('luxacris-media-audio');
    if(audio) {
      const url=audio.src;
      audio.removeAttribute('src');audio.load();audio.remove();URL.revokeObjectURL(url);
    }
    if(!last.window && video?.isConnected && video.currentSrc===source && Number.isFinite(video.duration)) {
      state.set.call(session,'paused');
      video.pause();
      video.currentTime=Math.min(video.duration,last.position);
    }
  }
  function publish(next) {
    if(next) {
      if(!desktop) {
        heldVideo=document.querySelector('#movie_player video.html5-main-video');
        heldSource=heldVideo?.currentSrc;
        connectionCheck=setInterval(checkConnection,1000);
        siteState=session.playbackState;
        siteMetadata=session.metadata;
        for(const action of site.keys()) register(action,null);
        for(const action of ignored) register(action,ignore);
      } else {
        for(const track of desktop.tracks) if(!next.tracks.includes(track)) register(track+'track',null);
      }
      if(next.window) {
        // The native window has the controls. Keep the held page out of playback
        // even if the browser reactivates its controller before the next status.
        register('play',ignore);register('pause',ignore);
        media.set.call(session,null);
        state.set.call(session,'none');
        position();
      } else {
        if(next.title!==desktop?.title) media.set.call(session,new MediaMetadata({title:next.title}));
        state.set.call(session,next.playback);
        const duration=next.duration>0 ? next.duration : Infinity;
        position({duration,playbackRate:next.speed,position:Math.min(duration,Math.max(0,next.position))});
      }
    } else if(desktop) {
      for(const action of ['play','pause',...ignored,...desktop.tracks.map(track=>track+'track')]) register(action,null);
      for(const [action,handler] of site) register(action,handler);
      media.set.call(session,siteMetadata);
      state.set.call(session,siteState);
      position(sitePosition);
      clearInterval(connectionCheck);
      siteMetadata=heldVideo=heldSource=null;
    }
    desktop=next;
  }
  document.addEventListener('luxacris-media-owner',event=>publish(event.detail ? JSON.parse(event.detail) : null));
})();
