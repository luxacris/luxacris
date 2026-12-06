// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* A read-only thumbnail preview: hovering never seeks or starts browser media. */
globalThis.LuxAcrisSeekPreview = function (getState) {
  const element=document.createElement('div');element.className='luxacris-preview';element.hidden=true;
  const crop=document.createElement('div');crop.className='luxacris-preview-crop';crop.hidden=true;
  const picture=document.createElement('img');picture.alt='';picture.referrerPolicy='no-referrer';
  const stamp=document.createElement('div');stamp.className='luxacris-preview-time';
  const chapter=document.createElement('div');chapter.className='luxacris-preview-chapter';chapter.hidden=true;
  crop.append(picture);element.append(crop,chapter,stamp);
  let player=null,bar=null,video=null,tile=null;
  function layout(){document.dispatchEvent(new Event('luxacris-layout'));}
  function drawTile(){
    crop.hidden=!tile || !picture.complete || tile.x+tile.width>picture.naturalWidth ||
      tile.y+tile.height>picture.naturalHeight;
    if(crop.hidden) return;
    const {x,y,height,scale}=tile;
    crop.style.height=`${height*scale}px`;
    picture.style.width=`${picture.naturalWidth*scale}px`;
    picture.style.height=`${picture.naturalHeight*scale}px`;
    picture.style.left=`${-x*scale}px`;
    picture.style.top=`${-y*scale}px`;
  }
  picture.onload=()=>{if(!element.hidden){drawTile();layout();}};
  picture.onerror=()=>{crop.hidden=true;layout();};
  function hide(){if(!element.hidden){element.hidden=true;layout();}}
  function show(event){
    const s=getState(),state=s.state;
    if(!s.seekable) return hide();
    const r=bar.getBoundingClientRect(),p=player.getBoundingClientRect();
    if(!r.width) return hide();
    const time=Math.max(0,Math.min(1,(event.clientX-r.left)/r.width))*state.duration;
    const width=Math.min(192,Math.max(80,p.width-24));
    element.style.width=`${width}px`;
    element.style.left=`${Math.max(8,Math.min(p.width-width-8,event.clientX-p.left-width/2))}px`;
    element.style.bottom=`${Math.max(0,p.bottom-r.top)+12}px`;
    stamp.textContent=LuxAcris.clock(time);
    chapter.textContent=LuxAcris.chapterAt(state.chapters,Math.min(time,state.duration-.001))?.title || '';
    chapter.hidden=!chapter.textContent;
    const entering=element.hidden;
    element.hidden=false;
    const b=state.storyboard;
    tile=null;
    if(video!==state.video){video=state.video;crop.hidden=true;picture.removeAttribute('src');}
    if(b?.sheets?.length && b.columns>0 && b.rows>0 && b.fps>0 && b.width>0 && b.height>0) {
      const index=Math.floor(Math.max(0,Math.min(time,state.duration-.001))*b.fps);
      const perSheet=b.columns*b.rows,sheet=Math.floor(index/perSheet),url=b.sheets[sheet];
      if(url && LuxAcris.storyboardUrl(url)) {
        const cell=index%perSheet;
        tile={x:(cell%b.columns)*b.width,y:Math.floor(cell/b.columns)*b.height,
          width:b.width,height:b.height,scale:width/b.width};
        const retry=entering && picture.complete && !picture.naturalWidth;
        if(picture.getAttribute('src')!==url || retry){crop.hidden=true;picture.src=url;}
        else drawTile();
      } else crop.hidden=true;
    } else crop.hidden=true;
    layout();
  }
  return {element,hide,show(event){if(player && bar) show(event);},mount(p,b){
    player=p;
    if(element.parentElement!==p) p.appendChild(element);
    if(bar!==b){bar=b;bar.addEventListener('pointermove',show);bar.addEventListener('pointerleave',hide);bar.addEventListener('pointercancel',hide);}
  }};
};
