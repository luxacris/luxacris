// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// YouTube's world: the audio track YouTube's player plays, read for a handoff and set at a return, and the captions
// it shows, read for a handoff, for the isolated scripts (content.js), which ask by an event and get the answer at
// once: {url, key, name, captions} as JSON, the address of the video the player has, the track's name in the
// desktop player and YouTube's ('' where it names none), the captions (shown), or null without YouTube's player;
// and the desktop player's sound set on YouTube's controls.
(() => {
  const TRACK=/^([A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3})\.\d+$/;
  // A tag of a track's stream, in its id: the format, ';', then the stream's tags as base64 key-value pairs (as a
  // format's address carries them: acont=descriptive, lang=en).
  function tag(id,name) {
    try {
      const text=atob(id.slice(id.indexOf(';')+1).replace(/-/g,'+').replace(/_/g,'/'));
      const at=text.indexOf(String.fromCharCode(name.length)+name+'\x12');
      return at<0 ? '' : text.substr(at+name.length+3,text.charCodeAt(at+name.length+2));
    } catch {return '';}
  }
  // A track of the player as the desktop player names it (youtube_audio.KEY): the language its id names ('de.3', on
  // the track or on an object it holds), '-desc' after it for a descriptive track (its stream's acont).
  function read(track) {
    let key='',name='',content='';
    for(const value of track && typeof track==='object' ? [track,...Object.values(track)] : []) {
      if(!value || typeof value!=='object' || typeof value.id!=='string') continue;
      const match=TRACK.exec(value.id);
      if(match) {key=match[1];name=typeof value.name==='string' ? value.name : '';}
      else if(value.id.includes(';')) content=tag(value.id,'acont');
    }
    return {key:key && content==='descriptive' ? `${key}-desc` : key,name};
  }
  const player=()=>document.getElementById('movie_player');
  // The captions YouTube's player shows: {language, generated} (the language it shows them in, a translation's where
  // it translates them; generated: its automatic captions, untranslated), 'off', or null where its player has no
  // caption options to read.
  function shown(site) {
    if(typeof site.getOption!=='function') return null;
    const track=site.getOption('captions','track');
    const language=track?.translationLanguage?.languageCode || track?.languageCode;
    return typeof language==='string' && language
      ? {language,generated:track.kind==='asr' && !track.translationLanguage} : 'off';
  }
  function answer() {
    let reading=null;
    try {
      const site=player();
      if(site?.getAudioTrack) reading={url:String(site.getVideoUrl?.() || ''),...read(site.getAudioTrack()),captions:shown(site)};
    } catch {}
    document.dispatchEvent(new CustomEvent('luxacris-audio',{detail:JSON.stringify(reading)}));
  }
  document.addEventListener('luxacris-audio-read',answer);
  // YouTube's player's sound read and set (player-controls.js, youtube): {level: a whole level 0-100, muted}, either
  // or both left out (a reading alone); the answer is its sound before, {level, muted}, or null without YouTube's
  // player. The mute first, where it differs, then the level: YouTube's unMute raises a low level to its own least.
  document.addEventListener('luxacris-sound-set',event=>{
    let before=null;
    try {
      const {level,muted}=JSON.parse(event.detail);
      const site=player();
      before={level:site.getVolume(),muted:site.isMuted()};
      if(typeof muted==='boolean' && muted!==before.muted) muted ? site.mute() : site.unMute();
      if(Number.isFinite(level)) site.setVolume(level);
    } catch {}
    document.dispatchEvent(new CustomEvent('luxacris-sound',{detail:JSON.stringify(before)}));
  });
  // The track the desktop player played, where the page's player has it; the answer says what plays then.
  document.addEventListener('luxacris-audio-set',event=>{
    const wanted=typeof event.detail==='string' ? event.detail : '';
    try {
      const site=player();
      const track=wanted && (site?.getAvailableAudioTracks?.() || []).find(t=>read(t).key===wanted);
      if(track) site.setAudioTrack(track);
    } catch {}
    answer();
  });
})();
