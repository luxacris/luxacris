// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// YouTube's world: the audio track YouTube's player plays, read for a handoff and set at a return, and the caption
// size the viewer chose there, for the isolated scripts (content.js), which ask by an event and get the answer at
// once: {url, key, name, captionSize} as JSON, the address of the video the player has, the track's name in the
// desktop player and YouTube's ('' where it names none), the caption size's step (its player's fontSizeIncrement;
// null where it cannot be read), or null without YouTube's player.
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
  function captionSize(site) {
    try {
      const step=site.getSubtitlesUserSettings?.()?.fontSizeIncrement;
      return Number.isInteger(step) ? step : null;
    } catch {return null;}
  }
  function answer() {
    let reading=null;
    try {
      const site=player();
      if(site?.getAudioTrack)
        reading={url:String(site.getVideoUrl?.() || ''),...read(site.getAudioTrack()),captionSize:captionSize(site)};
    } catch {}
    document.dispatchEvent(new CustomEvent('luxacris-audio',{detail:JSON.stringify(reading)}));
  }
  document.addEventListener('luxacris-audio-read',answer);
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
