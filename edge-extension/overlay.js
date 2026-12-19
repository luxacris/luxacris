// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* Report CSS geometry only (in Firefox also the viewport's place on the screen). The native app finds and checks
   the browser's windows itself (luxacris/attached_overlay.py). */
globalThis.LuxAcrisOverlay = function () {
  const rectangle = r => ({x:r.left,y:r.top,width:r.width,height:r.height});
  function visible(element) {
    // Opacity is composited through ancestors, not inherited. An invisible
    // popup's visible-looking child must not punch a hole through the video.
    if(getComputedStyle(element).visibility!=='visible') return false;
    for(let node=element;node;node=node.parentElement) {
      const style=getComputedStyle(node);
      if(node.hidden || style.display==='none' || Number(style.opacity)===0) return false;
    }
    return true;
  }
  function frame(enabled) {
    const player=document.querySelector('#movie_player');
    if(!enabled || !player || document.visibilityState==='hidden') return {visible:false};
    const r=player.getBoundingClientRect();
    if(r.width<2 || r.height<2) return {visible:false};
    const holes=[];
    // Native pixels cannot sit underneath DOM elements. Cut holes for the
    // transport strip, settings, notifications, tooltips and page overlays.
    for(const element of document.querySelectorAll(
      '.ytp-chrome-bottom,.ytp-chrome-top,.luxacris-menu,.luxacris-note,.luxacris-preview,.ytp-tooltip,'+
      '.ytp-popup:not(.luxacris-menu),ytd-masthead,tp-yt-paper-dialog,[role=dialog],[role=menu]')) {
      // Cheap geometry first: most page menus/dialogs are elsewhere or display:none,
      // and walking their ancestors' computed styles on every frame is costly.
      const a=element.getBoundingClientRect();
      if(a.width && a.height && a.right>r.left && a.left<r.right && a.bottom>r.top && a.top<r.bottom && visible(element)) {
        holes.push(rectangle(a));
        if(holes.length===32) break;
      }
    }
    // The transport strip, including the progress bar and its thumb's 10px
    // reserve, is a full-width dark band. The browser video is hidden there so
    // an old paused frame never shows through.
    const controls=player.querySelector('.ytp-chrome-bottom');
    const videoRect=rectangle(r);
    const fullscreen=!!document.fullscreenElement || player.classList.contains('ytp-fullscreen');
    if(controls && !player.classList.contains('luxacris-controls-idle')) {
      const c=controls.getBoundingClientRect();
      if(c.height>0 && c.top<r.bottom) {
        const top=Math.max(0,Math.min(r.height,c.top-10-r.top));
        // Windowed controls never hide, so the whole picture fits above them
        // (masking would cut off content and captions). Fullscreen controls come
        // and go; resizing the picture each time is jarring, so they overlay its
        // bottom like YouTube's own controls do.
        if(!fullscreen) videoRect.height=top;
        if(holes.length<32) holes.push({x:r.left,y:r.top+top,width:r.width,height:r.height-top});
      }
    }
    if(videoRect.height<2) return {visible:false};
    return {visible:true,title:document.title.slice(0,512),dpr:devicePixelRatio,
      width:innerWidth,height:innerHeight,rect:videoRect,holes,
      // The page's scroll, outside full screen (in YouTube's own the page scrolls as it will): a report the player
      // keeps for a size places the picture again only for the page at the same scroll.
      scroll:fullscreen ? null : [scrollX,scrollY],
      // Firefox draws every tab in its one window, where the player finds no window of the page's own: the page
      // gives its viewport's place on the screen (CSS pixels). Chromium has no such property.
      ...(typeof mozInnerScreenX==='number' ? {screen:{x:mozInnerScreenX,y:mozInnerScreenY}} : {})};
  }
  // Firefox's fingerprinting protection hides the page's place on the screen: the page reads 0, 0, and the window's
  // outer size as its own, which no window with a frame and toolbars has. In full screen (YouTube's, or the
  // browser's) a page reads the same without it, so there the last reading made outside full screen holds.
  let placeHidden=false;
  function hidesPlace() {
    if(typeof mozInnerScreenX==='number' && !matchMedia('(display-mode: fullscreen)').matches)
      placeHidden=mozInnerScreenX===0 && mozInnerScreenY===0 && outerWidth===innerWidth && outerHeight===innerHeight;
    return placeHidden;
  }
  hidesPlace();
  return {frame,hidesPlace};
};
