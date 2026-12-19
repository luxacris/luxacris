// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* YouTube's controls stay in place; the player owns its displayed playback timeline. */
globalThis.LuxAcrisControls = function ({getState, connect, disconnect, control, notify, showLog, notice}) {
  const style = document.createElement('style');
  style.textContent = `
    .luxacris-toggle.ytp-button{width:88px!important;display:inline-flex!important;
      align-items:center;justify-content:center;gap:7px;padding:0 8px!important;box-sizing:border-box;
      font:600 11px Arial!important;vertical-align:middle;color:#eee;border-radius:20px;flex-shrink:0}
    .luxacris-toggle:hover{background:#ffffff14}
    /* YouTube adds a second, narrower hover pill to every .ytp-button. */
    .luxacris-toggle.ytp-button::before{content:none!important;display:none!important}
    .luxacris-toggle:focus-visible{outline:2px solid white;outline-offset:-3px}
    .luxacris-switch-track{width:28px;height:16px;border-radius:8px;background:#ffffff40;
      display:inline-block;position:relative;transition:background .16s;flex:none}
    .luxacris-switch-thumb{position:absolute;top:2px;left:2px;width:12px;height:12px;
      border-radius:50%;background:white;transition:transform .16s;box-shadow:0 1px 2px #0005}
    .luxacris-toggle[aria-checked=true] .luxacris-switch-track{background:#ffd60a}
    .luxacris-toggle[aria-checked=true] .luxacris-switch-thumb,.luxacris-toggle-row[aria-checked=true] .luxacris-switch-thumb{background:#0f0f10;box-shadow:none}
    .luxacris-toggle[aria-checked=true] .luxacris-switch-thumb{transform:translateX(12px)}
    .luxacris-toggle[aria-busy=true] .luxacris-switch-track{opacity:.55}
    .luxacris-toggle:disabled{cursor:wait}
    @media (prefers-reduced-motion:reduce){.luxacris-switch-track,.luxacris-switch-thumb{transition:none}}
    .luxacris-menu.ytp-settings-menu{width:360px!important;max-width:calc(100% - 24px);height:auto!important;
      max-height:calc(100% - var(--luxacris-menu-bottom,64px) - 12px);box-sizing:border-box;
      overflow:auto;bottom:var(--luxacris-menu-bottom,64px)!important;right:12px!important;
      background:rgba(20,20,22,.94);border-radius:12px;padding:8px 0;z-index:2147483000;color:white;font:14px Arial}
    .luxacris-menu[hidden],.luxacris-note[hidden]{display:none!important}
    .luxacris-row{display:flex!important;align-items:center;width:100%;height:48px;min-height:48px;
      border:0;background:transparent;color:white;text-align:left;padding:0 20px;box-sizing:border-box;
      font:14px Arial;cursor:pointer;gap:16px}
    .luxacris-row:hover,.luxacris-row:focus-visible{background:#ffffff1a;outline:none}
    .luxacris-row:focus-visible{box-shadow:inset 0 0 0 2px white}
    .luxacris-row:disabled{opacity:.5;cursor:default;height:auto;padding-top:6px;padding-bottom:6px}
    .luxacris-row:disabled .luxacris-value{white-space:normal}
    .luxacris-icon{width:24px;height:24px;flex:none;display:flex;align-items:center;justify-content:center}
    .luxacris-icon svg{width:24px;height:24px;fill:white}
    .luxacris-icon img{width:24px;height:24px}
    .luxacris-arrow{width:18px;height:18px}
    .luxacris-split{display:flex;align-items:stretch}
    .luxacris-split .luxacris-row{flex:1;min-width:0;padding-right:12px}
    .luxacris-more,.luxacris-more-spacer{width:48px;flex:none}
    .luxacris-more{display:flex;align-items:center;justify-content:center;border:0;background:transparent;
      cursor:pointer;box-shadow:inset 1px 0 #ffffff1f}
    .luxacris-more:hover,.luxacris-more:focus-visible{background:#ffffff1a;outline:none}
    .luxacris-more:focus-visible{box-shadow:inset 0 0 0 2px white}
    .luxacris-toggle-row .luxacris-switch-track{width:36px;height:20px;border-radius:10px}
    .luxacris-toggle-row .luxacris-switch-thumb{width:16px;height:16px}
    .luxacris-toggle-row[aria-checked=true] .luxacris-switch-track{background:#ffd60a}
    .luxacris-toggle-row[aria-checked=true] .luxacris-switch-thumb{transform:translateX(16px)}
    .luxacris-section{padding:10px 20px 4px 60px;color:#a3a3ad;font:12px Arial}
    /* A short list of steps as one slider (the 'slider' rows: Motion's Pictures per second, the HDR output levels). */
    .luxacris-steps{padding:8px 20px 6px 60px}
    .luxacris-steps-head{display:flex;align-items:center;gap:16px;height:24px}
    .luxacris-steps-head .luxacris-icon{margin-left:-40px}
    .luxacris-step-range{display:block;width:100%;margin:6px 0 0;accent-color:#ffd60a;cursor:pointer}
    .luxacris-step-range:focus-visible{outline:2px solid white;outline-offset:2px}
    .luxacris-step-labels{position:relative;height:16px;color:#a3a3ad;font:12px Arial}
    .luxacris-step-labels span{position:absolute;transform:translateX(-50%);white-space:nowrap}
    .luxacris-step-labels span[data-greyed]{opacity:.5}
    .luxacris-page-note{padding:6px 20px 8px 60px;color:#a3a3ad;font:13px/1.4 Arial;white-space:normal}
    .luxacris-page-note[data-kind]{position:relative}
    .luxacris-page-note[data-kind=info]{color:#7cc0ff}
    .luxacris-page-note[data-kind=warning]{color:#c2a6ff}
    .luxacris-note-icon{position:absolute;left:24px;top:6px;width:18px;height:18px;background:currentColor;
      -webkit-mask:var(--luxacris-glyph) center/contain no-repeat;mask:var(--luxacris-glyph) center/contain no-repeat}
    /* The Rescale pipeline's bands (rescale_pipeline.band_picture): the band this video is in is selected. */
    .luxacris-bands{display:flex;gap:4px;padding:8px 20px 4px}
    .luxacris-band{flex:1;min-width:0;border:1px solid #7a7a84;border-radius:4px;background:#26262a;padding:6px 4px;
      text-align:center;font:12px/16px Arial;color:#f5f5f7;overflow-wrap:anywhere}
    .luxacris-band[data-current]{border:2px solid #ffd60a;background:#403a1c;padding:5px 3px}
    .luxacris-band-title{display:block;color:#a3a3ad}
    .luxacris-native-active .ytp-play-button svg{visibility:hidden!important}
    .luxacris-native-active .ytp-play-button{position:relative}
    /* The player's caption state replaces YouTube's indicator, which reflects the held browser video. */
    .ytp-subtitles-button[data-luxacris-cc]{position:relative}
    .ytp-subtitles-button[data-luxacris-cc]::after{content:none!important}
    .ytp-subtitles-button[data-luxacris-cc=on]::after{content:''!important;display:block!important;position:absolute!important;
      left:28%!important;right:28%!important;width:auto!important;bottom:6px!important;top:auto!important;height:3px!important;
      border-radius:2px!important;background:#f00!important;opacity:1!important;transform:none!important;pointer-events:none}
    /* Playback info: the player's I overlay, marked like captions while it shows. */
    .luxacris-info-button{display:none!important;position:relative}
    .luxacris-native-active .luxacris-info-button:not([hidden]){display:inline-block!important}
    .luxacris-info-button img{width:24px;height:24px;position:absolute;inset:0;margin:auto;pointer-events:none}
    .luxacris-info-button[aria-pressed=true]::after{content:'';display:block;position:absolute;left:28%;right:28%;
      bottom:6px;height:3px;border-radius:2px;background:#f00;pointer-events:none}
    .luxacris-attached video.html5-main-video{opacity:0!important}
    .luxacris-attached{background:#000!important}
    .luxacris-attached .ytp-chrome-bottom{opacity:1!important;background:#000!important}
    .luxacris-attached.luxacris-controls-idle .ytp-chrome-bottom,
    .luxacris-attached.luxacris-controls-idle .ytp-chrome-top,
    .luxacris-attached.luxacris-controls-idle .ytp-tooltip{opacity:0!important;visibility:hidden!important;pointer-events:none!important}
    .luxacris-attached.luxacris-controls-idle{cursor:none!important}
    .luxacris-attached .ytp-pause-overlay,.luxacris-attached .ytp-spinner,
    .luxacris-attached .ytp-cued-thumbnail-overlay,
    .luxacris-native-active .ytp-caption-window-container,
    .luxacris-native-active .ytp-time-display:not(.luxacris-time),
    .luxacris-native-active .ytp-chapter-container,
    .luxacris-native-active .ytp-progress-bar-container,
    .luxacris-native-active .ytp-tooltip{display:none!important}
    .luxacris-timeline,.luxacris-time{display:none!important}
    .luxacris-native-active .luxacris-time{display:inline-flex!important;align-items:center;
      color:white!important;vertical-align:top;white-space:nowrap}
    /* Keep the whole thumb inside overlay.js's 10px reserve above this strip. */
    .luxacris-native-active .luxacris-timeline{display:block!important;position:absolute;left:0;right:0;
      top:-8px;height:16px;cursor:pointer;touch-action:none;z-index:1;visibility:visible!important;opacity:1!important}
    .luxacris-timeline::before,.luxacris-timeline-fill{position:absolute;left:0;top:6px;height:4px;border-radius:2px}
    .luxacris-timeline::before{content:'';width:100%;background:#ffffff40}
    .luxacris-timeline-fill{width:100%;background:linear-gradient(90deg,#ff6b1a,#ffd60a);transform-origin:left;pointer-events:none}
    .luxacris-timeline-thumb{position:absolute;top:2px;width:12px;height:12px;border-radius:50%;
      background:#ffd60a;transform:translateX(-50%);pointer-events:none}
    .luxacris-chapter-markers{pointer-events:none;position:absolute;inset:0}
    .luxacris-chapter-marker{position:absolute;top:6px;height:4px;width:3px;background:#000;transform:translateX(-50%)}
    .luxacris-chapter-button{display:none!important;align-items:center;gap:8px;max-width:clamp(80px,20vw,260px);
      padding:0 8px;border:0;background:transparent;color:white;font:13px Arial;cursor:pointer;vertical-align:top}
    .luxacris-native-active .luxacris-chapter-button:not([hidden]){display:inline-flex!important;height:100%}
    .luxacris-chapter-button span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .luxacris-chapter-button:hover{color:#ddd}
    .luxacris-chapter-button:focus-visible{outline:2px solid white;outline-offset:-3px}
    .luxacris-row[data-chapter] .luxacris-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .luxacris-row[data-chapter][aria-current=true]{background:#ffffff14}
    .luxacris-row[data-chapter] .luxacris-value{flex:none}
    .luxacris-timeline:focus-visible{outline:2px solid white;outline-offset:2px}
    .luxacris-preview{position:absolute;z-index:2147482998;pointer-events:none;background:#181818;
      color:white;border-radius:8px;overflow:hidden;box-shadow:0 2px 10px #0008;font:600 13px Arial;text-align:center}
    .luxacris-preview[hidden],.luxacris-preview-crop[hidden]{display:none!important}
    .luxacris-preview-crop{position:relative;overflow:hidden;width:100%}
    .luxacris-preview img{position:absolute;max-width:none;max-height:none}
    .luxacris-preview-time{padding:6px}
    /* Readings that change while shown hold their width. */
    .luxacris-menu *,.luxacris-preview-time{font-variant-numeric:tabular-nums!important}
    .luxacris-preview-chapter{padding:8px 8px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .luxacris-preview-chapter[hidden]{display:none!important}
    .luxacris-transport-icon{display:none;width:28px;height:28px;position:absolute;inset:0;margin:auto;pointer-events:none}
    .luxacris-native-active .luxacris-transport-icon{display:block}
    .luxacris-name{flex:1}.luxacris-value{color:#a3a3ad;font-size:13px;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .luxacris-note{position:absolute;top:16px;left:16px;right:16px;pointer-events:none;width:fit-content;
      max-width:calc(100% - 32px);padding:10px 14px;background:#181818ed;border-radius:4px;
      color:white;font:13px Arial;z-index:2147482999}
    /* The note's error form: the error's icon and word, the text, then its actions (the player's error banner);
       its notice form the same without the icon (the players' notice of a new version). */
    .luxacris-note[data-kind=error],.luxacris-note[data-kind=notice]{display:flex;align-items:flex-start;gap:8px;
      padding:6px 6px 6px 12px;pointer-events:auto}
    .luxacris-note-mark{flex:none;width:18px;height:18px;margin-top:4px;background:#ff5f9e;
      -webkit-mask:var(--luxacris-glyph) center/contain no-repeat;mask:var(--luxacris-glyph) center/contain no-repeat}
    .luxacris-note-text{flex:1;min-width:0;padding:4px 4px 4px 0;line-height:18px;user-select:text}
    .luxacris-note-action{flex:none;border:0;border-radius:4px;background:transparent;color:white;
      font:600 13px Arial;padding:4px 10px;line-height:18px;cursor:pointer}
    .luxacris-note-action:hover{background:#ffffff1f}
    .luxacris-note-action:focus-visible{outline:2px solid white;outline-offset:-2px}
  `;
  document.documentElement.appendChild(style);
  // Every control here answers the user only (LuxAcris.trusted): a click or key a page script makes
  // does nothing. `press` is this script's own click on a control (ArrowRight on a switch row,
  // closing YouTube's own menu): that one event is let through, by its token in `own`, which the
  // page cannot reach (its scripts run in another world); a click a page listener makes while it
  // runs is another event, and is refused. The token lasts only while the event is dispatched: a
  // listener that keeps the event cannot replay it later as ours.
  const own=new WeakSet();
  const trusted=event=>own.has(event) || LuxAcris.trusted(event);
  function press(element) {
    const event=new MouseEvent('click',{bubbles:true,cancelable:true,composed:true,view:window});
    own.add(event);
    try { element.dispatchEvent(event); } finally { own.delete(event); }
  }
  const toggle = document.createElement('button');
  toggle.className = 'ytp-button luxacris-toggle';
  const switchLabel=document.createElement('span');switchLabel.textContent='Lux Acris';
  const track=document.createElement('span');track.className='luxacris-switch-track';track.setAttribute('aria-hidden','true');
  const thumb=document.createElement('span');thumb.className='luxacris-switch-thumb';track.appendChild(thumb);
  toggle.append(switchLabel,track);
  toggle.type='button';
  toggle.setAttribute('role','switch');
  toggle.setAttribute('aria-checked','false');
  toggle.title = 'Play in the desktop player';
  toggle.setAttribute('aria-label', 'Play with Lux Acris');
  toggle.onclick = event => {if(trusted(event)) getState().active ? disconnect() : connect(true);};
  const menu = document.createElement('div');
  menu.className = 'ytp-popup ytp-settings-menu luxacris-menu';
  menu.hidden = true;
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', 'Lux Acris settings');
  const note = document.createElement('div');
  note.className = 'luxacris-note';
  note.hidden = true;
  note.setAttribute('role', 'status');
  // The note's error form (render's `failed`), as the player's error banner: the error's icon and word, the
  // reason, then Show log (the player's Playback log) and Close.
  const noteMark=document.createElement('span');noteMark.className='luxacris-note-mark';
  noteMark.setAttribute('aria-hidden','true');
  noteMark.style.setProperty('--luxacris-glyph',`url("${chrome.runtime.getURL('icons/alert-octagon.png')}")`);
  const noteText=document.createElement('span');noteText.className='luxacris-note-text';
  function noteAction(text,tip,act) {
    const button=document.createElement('button');button.type='button';button.className='luxacris-note-action';
    button.textContent=text;button.title=tip;
    button.onclick=event=>{event.stopPropagation();if(trusted(event)) act();};
    return button;
  }
  const noteActions=[noteAction('Show log','Open the Playback log',()=>showLog()),
    noteAction('Close','Close this message',()=>notify(''))];       // through the note's owner (content.js)
  // Whether a message holds the note (a line for 5 s, an error until it is closed); where none does, the notice that is
  // due (content.js, `notice`: {key, text, download, close}) in the note's notice form (showNotice).
  let noteMessage=false, noticeShown=null;
  const noticeText=document.createElement('span');noticeText.className='luxacris-note-text';
  // The notice stays until its Close or until it is no longer due; drawn again only when another one is due, so the
  // keyboard's focus stays on its buttons.
  function showNotice() {
    if(noteMessage) return;
    const due=notice?.() || null;
    note.hidden=!due;
    if(due?.key===noticeShown) return;
    noticeShown=due?.key ?? null;
    if(!due) return;
    noticeText.textContent=due.text;note.dataset.kind='notice';
    note.replaceChildren(noticeText,...(due.download ? [noteAction('Download',due.download.tip,due.download.open)] : []),
      noteAction('Close','Close this message',due.close));
  }
  // YouTube continues updating its own timeline while its media is held.
  // Separate nodes avoid a polling/MutationObserver write race and make returning
  // to the browser simply reveal YouTube's current, unmodified timeline.
  const timeline=document.createElement('div');
  timeline.className='luxacris-timeline';
  timeline.tabIndex=0;timeline.setAttribute('role','slider');
  timeline.setAttribute('aria-label','Desktop player position');
  timeline.setAttribute('aria-valuemin','0');
  const timelineFill=document.createElement('span');timelineFill.className='luxacris-timeline-fill';
  const timelineThumb=document.createElement('span');timelineThumb.className='luxacris-timeline-thumb';
  const chapterMarkers=document.createElement('span');chapterMarkers.className='luxacris-chapter-markers';chapterMarkers.setAttribute('aria-hidden','true');
  timeline.append(timelineFill,chapterMarkers,timelineThumb);
  const timeDisplay=document.createElement('span');timeDisplay.className='luxacris-time ytp-time-display';
  const chapterButton=document.createElement('button');chapterButton.type='button';chapterButton.className='luxacris-chapter-button';chapterButton.hidden=true;
  chapterButton.setAttribute('aria-haspopup','menu');chapterButton.setAttribute('aria-expanded','false');
  const chapterTitle=document.createElement('span');
  const chapterArrow=document.createElement('span');chapterArrow.textContent='›';chapterArrow.setAttribute('aria-hidden','true');
  chapterButton.append(chapterTitle,chapterArrow);
  chapterButton.onclick=event=>{event.stopPropagation();if(trusted(event) && current())!menu.hidden && page==='chapters'?close():show('chapters');};
  // Playback info, left of the captions button as in the player's own control bar.
  const infoButton=document.createElement('button');infoButton.type='button';
  infoButton.className='ytp-button luxacris-info-button';infoButton.hidden=true;
  infoButton.title='Playback info';infoButton.setAttribute('aria-label','Playback info');
  infoButton.setAttribute('aria-pressed','false');
  infoButton.appendChild(asset('information-outline'));
  infoButton.onclick=event=>{event.stopPropagation();if(trusted(event) && current()) control('info',!getState().state?.info);};
  const preview=LuxAcrisSeekPreview(getState);
  let player = null, page = 'main', noteTimer, menuPhase, menuRevision=0;
  // Subtitle delay steps sent and not answered yet: their replies must not undo a newer step.
  let delaysInFlight=0;
  // scrub: a press on the seek bar until it ends (null: none), {id: the pointer that pressed it, video and playId: the
  // playback it was pressed in, time: the time under it}: the bar and the time show it, and the player seeks there
  // once, at the release, not at each move.
  let idleTimer, lastPointer=null, lastPlaybackKey='', scrub=null, lastSubtitle=null;
  const queued=new Map(), sending=new Set();
  // Original YouTube attributes, restored as soon as the player no longer owns a control.
  const originals=new WeakMap();
  const glyphs = {post:'auto-fix',speed:'play-speed',quality:'tune',subtitle:'closed-caption-outline',
    size:'format-size',delay:'timer-outline',display:'hdr',audio:'music-note-outline',second:'format-vertical-align-top',
    text:'format-color-text',mode:'translate',view:'aspect-ratio',shots:'camera-outline'};
  function asset(name, className='') {
    const img=document.createElement('img');img.src=chrome.runtime.getURL(`icons/${name}.png`);
    img.alt='';img.className=className;return img;
  }
  let subtitleSignature='',chapterSignature='',menuChapterSignature='',qualitySignature='',pageSignature='';
  const qualityState=state=>JSON.stringify([state?.qualities,state?.signedIn,state?.signinIssue,
    getState().error,getState().signinPending]);
  // The player's pages the Subtitles/CC page leads to, with their rows' glyphs, then its slider Brightness in HDR
  // ('sub_hdr'), and what that page shows.
  const subtitleRows=[['sub_second','second'],['sub_style','size'],['sub_text','text'],['sub_delay','delay'],['sub_mode','mode']];
  const subtitleState=state=>JSON.stringify([state?.subtitleMenu,state?.subtitle,
    ...subtitleRows.map(([id])=>menuRow(id)?.value),state?.menuRows?.sub_hdr]);
  const labels = {chapters:'Chapters',post:'Post-processing',speed:'Playback speed',quality:'Quality',subtitle:'Subtitles/CC',
    subtitleMore:'More languages',mode:'Playback location',display:'HDR output',audio:'Audio',view:'Picture size',
    shots:'Screenshots'};
  const parents = {subtitleMore:'subtitle'};
  function row(name, value, callback, key, selected=false, arrow=false) {
    const button = document.createElement('button');
    button.className = 'luxacris-row';
    button.type = 'button';
    button.setAttribute('role', selected ? 'menuitemradio' : 'menuitem');
    if (selected) button.setAttribute('aria-checked','true');
    const glyph = document.createElement('span');
    glyph.className = 'luxacris-icon';
    if (glyphs[key]) glyph.appendChild(asset(glyphs[key]));
    else if (key==='back') glyph.appendChild(asset('chevron-left'));
    else if (selected) glyph.appendChild(asset('check'));
    const label = document.createElement('span');
    label.className = 'luxacris-name';label.textContent = name;
    const detail = document.createElement('span');
    detail.className = 'luxacris-value';detail.textContent = value || '';
    button.append(glyph,label,detail);
    if (arrow) button.appendChild(asset('chevron-right','luxacris-arrow'));
    button.onclick = event => {event.stopPropagation();if(trusted(event)) callback();};
    return button;
  }
  // YouTube-style switch row. The row toggles the effect; the chevron beside it
  // (or ArrowRight) opens that effect's advanced options.
  function toggleRow(name, detail, checked, onToggle, advanced=null, disabled=false) {
    const wrap=document.createElement('div');wrap.className='luxacris-split';
    const button=row(name,detail,onToggle,null);
    button.classList.add('luxacris-toggle-row');
    button.setAttribute('role','menuitemcheckbox');button.setAttribute('aria-checked',String(!!checked));
    const track=document.createElement('span');track.className='luxacris-switch-track';track.setAttribute('aria-hidden','true');
    const thumb=document.createElement('span');thumb.className='luxacris-switch-thumb';track.appendChild(thumb);
    button.appendChild(track);button.disabled=disabled;
    wrap.appendChild(button);
    if(advanced) {
      const more=document.createElement('button');more.type='button';more.className='luxacris-more';
      more.setAttribute('role','menuitem');more.setAttribute('aria-label',`${name} options`);more.title=`${name} options`;
      more.appendChild(asset('chevron-right','luxacris-arrow'));
      more.onclick=event=>{event.stopPropagation();if(trusted(event)) advanced();};
      wrap.appendChild(more);
    } else {
      const spacer=document.createElement('span');spacer.className='luxacris-more-spacer';wrap.appendChild(spacer);
    }
    return wrap;
  }
  function section(text) {
    const label=document.createElement('div');label.className='luxacris-section';label.textContent=text;return label;
  }
  // The Rescale pipeline's bands side by side, each with its chain and range; one picture for
  // screen readers, named by every band.
  function bandPicture(item) {
    const strip=document.createElement('div');strip.className='luxacris-bands';strip.setAttribute('role','img');
    const bands=Array.isArray(item.bands) ? item.bands : [];
    strip.setAttribute('aria-label',bands.map(b=>`${b.title}: ${b.chain}`).join(', '));
    bands.forEach((band,index)=>{
      const cell=document.createElement('div');cell.className='luxacris-band';
      if(index===item.current) cell.dataset.current='';
      const chain=document.createElement('span');chain.textContent=String(band.chain || '');
      const title=document.createElement('span');title.className='luxacris-band-title';title.textContent=String(band.title || '');
      cell.append(chain,title);strip.appendChild(cell);
    });
    return strip;
  }
  // Apply a change and show a page afterwards, unless the menu moved on meanwhile.
  function apply(type, value, next) {
    return async()=>{
      const revision=menuRevision;
      // Staying on this page keeps keyboard focus on the row that was used.
      const focused=document.activeElement;
      const name=next===page && menu.contains(focused) ? focused.querySelector('.luxacris-name')?.textContent : null;
      const slider=next===page && focused?.matches?.('.luxacris-step-range') ? focused.closest('[data-row]')?.dataset.row : null;
      const delay=type==='subtitleDelay';
      if(delay) delaysInFlight++;
      let response;
      // The request names the page shown after it: the reply brings it where it changed. A presets command
      // also names it in its value, as an older host reads it (olderHostGives).
      const sent=type==='preset' ? {change:value,page:olderHostGives(next) ? next : null} : value;
      try {response=await control(type,sent,next);} finally {if(delay) delaysInFlight--;}
      // The reply is the player's status after the change: its pages say what runs now.
      const live=getState().state;
      if(response?.ok && live && (response.menu || response.menuRows)) {
        for(const key of ['menu','menuRows','picture','pictureSummary','compare']) if(key in response) live[key]=response[key];
        // A newer step is still on its way: the delay it applied here stands until the last reply lands
        // (that one is the host's delay after every step).
        if(!delaysInFlight) live.subtitleDelay=response.subtitleDelay;
      }
      if(menu.hidden || revision!==menuRevision) return;
      reshow(next,name,slider);
    };
  }
  // Show `target`: the page that was open keeps its scroll, and the row (by name) or slider that had the focus
  // gets it again, whatever brought the change (its own action, or a status that changed what it says).
  function reshow(target,name,slider) {
    const scroll=target===page ? menu.scrollTop : null;
    show(target);
    if(scroll!==null) menu.scrollTop=scroll;
    if(name) [...menu.querySelectorAll('button')].find(b=>b.querySelector('.luxacris-name')?.textContent===name)?.focus({preventScroll:true});
    if(slider) [...menu.querySelectorAll('[data-row]')].find(row=>row.dataset.row===slider)?.querySelector('.luxacris-step-range')?.focus({preventScroll:true});
  }
  function qualityName(state, v) {
    return state?.qualities?.find(q=>q.value===v)?.label || (v==='premium' ? 'Premium' : v ? `${v}p` : 'Auto');
  }
  function value(key) {
    const {state} = getState();
    if(key==='mode') return getState().mode==='attached' ? 'In the page' : 'Detached window';
    if (!state) return '';
    if (key === 'speed') return state?.speed === 1 ? 'Normal' : `${state?.speed || 1}×`;
    if (key === 'quality') return state?.quality ? qualityName(state,state.quality) : state?.videoHeight ? `Auto · ${state.videoHeight}p` : 'Auto';
    if (key === 'subtitle') {
      const tracks=state?.subtitleMenu ? [...state.subtitleMenu.primary,...state.subtitleMenu.more] : [];
      return tracks.find(t=>t.id===state.subtitle)?.name || 'Off';
    }
    if (key === 'post') return state?.compare ? 'Original · comparison' : state?.pictureSummary || '';
    if (['display','audio','view','shots'].includes(key)) return menuRow(key)?.value || '';
    return '';
  }
  // The player's pages as its own gear menu has them (player_ui.menu_page): the same rows, order, values,
  // statuses and tooltips. Each is kept as the player last sent it, with its revision, and drawn only while it
  // is the player's: its revision the one the latest reply gives for it (pageRevisions). Otherwise the page is
  // asked for ('page'); while it shows, every request names it (shown()) and a reply brings it where it changed.
  // An older host (no menuRows) sends every page but the presets' with its status ('menu') and gives the presets
  // pages on request; it sends no revisions, of them or with them: those count as current and are asked for each
  // time they show, as before.
  const pages={};
  const olderHostGives=id=>/^(preset|fit_)/.test(id);
  const fresh=id=>!!pages[id] && getState().state?.pageRevisions?.[id]===pages[id].revision;
  // The host has page `id` of its own (Playback speed: the player's steps, where an older host leaves this menu's list).
  const hostHas=id=>Number.isInteger(getState().state?.pageRevisions?.[id]);
  function modelPage(id) {
    const older=getState().state?.menu;
    if(older && typeof older==='object' && older[id] && Array.isArray(older[id].rows)) return older[id];
    return fresh(id) && Array.isArray(pages[id].rows) ? pages[id] : null;
  }
  // A page opened from a row: until the page is drawn, its heading and Back are that row's (at the click).
  const opened={};
  function open(id,title) {opened[id]={title,parent:page};show(id);}
  // The row that opens a player's page from this menu's own pages (HDR output, Size and position, Subtitle delay):
  // the status's menuRows; an older host's page carries it.
  const menuRow=id=>getState().state?.menuRows?.[id] || modelPage(id);
  // The page a request names: the one shown after it (`next`), else the one open, with the revision held of
  // it; null for none. A page that is this menu's own gets nothing from the player.
  function shown(next) {
    const id=next===undefined ? (menu.hidden ? null : page) : next;
    if(id==null) return {page:null};
    return Number.isInteger(pages[id]?.revision) ? {page:id,pageRevision:pages[id].revision} : {page:id};
  }
  // Every reply that brings pages (content.js hands each one here).
  function received(response) {
    if(response?.ok && response.pages && typeof response.pages==='object') Object.assign(pages,response.pages);
  }
  const pageIds={subtitles:'subtitle'};   // the player's page ids that are this menu's own pages
  // A page's explanatory text. 'info' and 'warning' (player_ui.SettingsMenu.note) start with their
  // word and carry their icon and hue, as in the player's gear menu.
  const noteKinds={info:['Note: ','information-outline'],warning:['Warning: ','alert']};
  function pageNote(text, kind=null) {
    const label=document.createElement('div');label.className='luxacris-page-note';
    const known=noteKinds[kind];
    label.textContent=known ? known[0]+text : text;
    if(known) {
      label.dataset.kind=kind;
      const mark=document.createElement('span');mark.className='luxacris-note-icon';mark.setAttribute('aria-hidden','true');
      mark.style.setProperty('--luxacris-glyph',`url("${chrome.runtime.getURL(`icons/${known[1]}.png`)}")`);
      label.prepend(mark);
    }
    return label;
  }
  // A model row's own glyph (the HDR output rows carry theirs), in place of the check mark.
  function setGlyph(element, glyph) {
    const icon=element.querySelector('.luxacris-icon');
    if(glyph && icon) icon.replaceChildren(asset(glyph));
    return element;
  }
  // A step slider's drag, one at a time: its owner, tied to the menu it started in and, through it, the video it
  // previews (another video redraws the menu: its phase changes; content.js sends a request only for the page's own
  // video). A live row (Brightness, Contrast, Saturation) shows each step on the picture while the handle moves
  // ('preview', nothing saved): one step at a time goes to the player, the newest waiting in place of an older one.
  // The drag ends without saving (end) where the handle is let go without a pick, at Escape and every close or
  // redraw of the menu and when the pointer or the window is lost: a waiting step gives way to the end. Only a
  // trusted pick saves (picked: a waiting step is dropped, the pick's request follows). The page going ends it in
  // the background script (dragLeft).
  let drag=null;
  function startDrag(live) {
    drag?.end();
    let sent='{}', waiting=null, busy=false, over=false;
    const send=()=>{
      if(busy || waiting===null) return;
      const value=waiting;waiting=null;busy=true;sent=JSON.stringify(value);
      Promise.resolve(control('preview',value)).finally(()=>{busy=false;send();});
    };
    const own={
      open:()=>!over,
      step(change) {
        if(!own.open()) {own.end();return;}
        const text=JSON.stringify(change);
        if(live && text!==(waiting===null ? sent : JSON.stringify(waiting))) {waiting=change;send();}
      },
      end() {
        if(over) return;
        over=true;if(drag===own) drag=null;
        waiting=live && sent!=='{}' ? {} : null;
        send();
      },
      picked() {over=true;waiting=null;if(drag===own) drag=null;},
    };
    drag=own;
    return own;
  }
  window.addEventListener('blur',()=>drag?.end());
  // A short list of steps as one slider: the step under the handle shows while it moves; letting go (or a key)
  // picks it. A greyed step is skipped: the keys step over it, the handle goes to the nearest one that can be picked.
  function stepSlider(item,type,id) {
    const wrap=document.createElement('div');wrap.className='luxacris-steps';
    if(item.tip) wrap.title=item.tip;
    const head=document.createElement('div');head.className='luxacris-steps-head';
    const name=document.createElement('span');name.className='luxacris-name';name.textContent=item.title;
    const shown=document.createElement('span');shown.className='luxacris-value';shown.textContent=item.value || '';
    if(item.glyph) {const glyph=document.createElement('span');glyph.className='luxacris-icon';glyph.appendChild(asset(item.glyph));head.appendChild(glyph);}
    head.append(name,shown);wrap.appendChild(head);
    const steps=Array.isArray(item.steps) ? item.steps : [];
    if(steps.length<2) return wrap;
    const chosen=steps.findIndex(step=>step.checked);
    const usable=index=>!!steps[index] && steps[index].enabled!==false;
    const nearest=place=>steps.reduce((best,_,index)=>usable(index) && (best==null || Math.abs(index-place)<Math.abs(best-place)) ? index : best,null);
    const range=document.createElement('input');range.type='range';range.className='luxacris-step-range';
    range.min='0';range.max=String(steps.length-1);range.step='1';
    range.setAttribute('aria-label',item.title);
    const showAt=index=>{
      range.value=String(Math.max(0,index));
      shown.textContent=index===chosen || index<0 ? item.value || '' : steps[index].title;
      range.setAttribute('aria-valuetext',index>=0 ? steps[index].title : item.value || '');
    };
    showAt(chosen);
    let mine=null;      // the drag of this slider's last press (startDrag), until its release's change event
    // `gesture`: the drag the pick ends (a release's); a key's pick has none.
    const pick=(index,event,gesture)=>{
      // The step in effect sends nothing, unless the row says repick (White level and Expansion peak: picked
      // again, it also picks the SDR mode that uses it).
      if(index==null || (index===chosen && !item.repick) || !trusted(event)) {gesture?.end();showAt(chosen);return;}
      gesture?.picked();
      // Until the reply the open page is not drawn again: a status from before the pick would show the old step.
      showAt(index);range.dataset.held='';
      Promise.resolve(apply(type,steps[index].change,id)()).finally(()=>{delete range.dataset.held;});
    };
    range.oninput=event=>{
      const index=nearest(Number(range.value));
      if(index==null || !trusted(event) || (mine && !mine.open())) return;
      showAt(index);
      mine?.step(index===chosen ? {} : steps[index].change);
    };
    // While the thumb is held the open page is not drawn again (that would drop the drag).
    range.onpointerdown=event=>{
      if((event.button!==undefined && event.button!==0) || !trusted(event)) return;   // the main button moves or picks
      range.dataset.held='';
      mine=startDrag(!!item.live);
      const up=event=>{
        delete range.dataset.held;window.removeEventListener('pointerup',up,true);window.removeEventListener('pointercancel',up,true);
        if(!mine) return;                               // picked: its change event came first
        if(!mine.open()) {showAt(chosen);return;}       // ended meanwhile: its change event, if one comes, picks nothing
        // Released on the step in effect: no change event comes; a row that repicks sends it all the same.
        if(item.repick && event.type==='pointerup' && nearest(Number(range.value))===chosen) {
          const gesture=mine;mine=null;pick(chosen,event,gesture);return;
        }
        if(event.type==='pointercancel' || nearest(Number(range.value))===chosen) {mine.end();showAt(chosen);}
        setTimeout(()=>render(),0);     // after the release's own change event: what changed meanwhile shows
      };
      window.addEventListener('pointerup',up,true);window.addEventListener('pointercancel',up,true);
    };
    range.onchange=event=>{
      event.stopPropagation();
      const gesture=mine;mine=null;
      if(gesture && !gesture.open()) {showAt(chosen);return;}     // a drag that ended without a pick picks nothing
      pick(nearest(Number(range.value)),event,gesture);
    };
    range.onkeydown=event=>{
      if(item.repick && (event.key==='Enter' || event.key===' ')) {
        event.preventDefault();event.stopPropagation();pick(chosen,event);return;      // the step in effect, again
      }
      const move={ArrowLeft:-1,ArrowRight:1,PageDown:-1,PageUp:1,Home:-Infinity,End:Infinity}[event.key];
      if(move===undefined) return;
      event.preventDefault();event.stopPropagation();
      let index;
      if(Math.abs(move)===Infinity) index=move<0 ? nearest(0) : nearest(steps.length-1);
      else {
        // With no step in effect (Off · capped), Right takes the lowest step and Left does nothing.
        index=(chosen<0 ? (move>0 ? -1 : -2) : chosen)+move;
        while(index>=0 && index<steps.length && !usable(index)) index+=move;
        if(index<0 || index>=steps.length) index=null;
      }
      pick(index,event);
    };
    const labels=document.createElement('div');labels.className='luxacris-step-labels';labels.setAttribute('aria-hidden','true');
    steps.forEach((step,index)=>{
      const label=document.createElement('span');label.textContent=step.label;
      // Centred on its step: the thumb's centre travels 8px inside each end of the track.
      label.style.left=`calc(8px + (100% - 16px) * ${index/(steps.length-1)})`;
      if(!usable(index)) {label.dataset.greyed='';if(step.tip) label.title=step.tip;}
      labels.appendChild(label);
    });
    wrap.append(range,labels);
    return wrap;
  }
  // Keys the browser keeps for itself and never gives the page (Edge's web capture, Ctrl+Shift+S): a row that runs a
  // key's action ('key') names only a key the page receives.
  const browserKeeps=/\bEdg\//.test(navigator.userAgent) ? ['Ctrl+Shift+S'] : [];
  function renderModel(id,model) {
    const state=getState().state;
    pageSignature=JSON.stringify(model);
    // The browser action a row's change goes with: Post-processing's 'picture', or the HDR
    // output pages' 'display' (display_menu).
    const type=model.action || 'picture';
    for(const item of model.rows) {
      let element=null,tip=item.tip || '';
      if(item.kind==='section') {menu.appendChild(section(item.text));continue;}
      if(item.kind==='note') {menu.appendChild(pageNote(item.text,item.tone));continue;}
      if(item.kind==='status') {menu.appendChild(pageNote(item.text)).dataset.status='';continue;}
      if(item.kind==='bands') {menu.appendChild(bandPicture(item));continue;}
      if(item.kind==='slider') {menu.appendChild(stepSlider(item,type,id)).dataset.row=item.title;continue;}
      if(item.kind==='toggle') {
        element=setGlyph(toggleRow(item.title,item.value,item.checked,apply(item.action || type,item.change,item.next || id),
          item.page ? ()=>open(item.page,item.title) : null,item.enabled===false),item.glyph);
        if(tip) element.querySelector('.luxacris-toggle-row').title=tip;
      } else if(item.kind==='link') {
        element=setGlyph(row(item.title,item.value,()=>open(item.page,item.title),null,false,true),item.glyph);
      } else if(item.kind==='choice') {
        // A row without a change only shows a value (a custom peak); a disabled one says why in its tip. Its next page
        // may be this menu's own (the Subtitles/CC page's: pageIds).
        const next=pageIds[item.next] || item.next || (item.stay ? id : 'post');
        const value=type==='key' && browserKeeps.includes(item.value) ? '' : item.value;
        element=row(item.title,value,item.change==null ? ()=>{} : apply(type,item.change,next),null,item.checked);
        setGlyph(element,item.glyph);
        element.disabled=item.enabled===false;
        element.setAttribute('role','menuitemradio');element.setAttribute('aria-checked',String(!!item.checked));
      } else if(item.kind==='compare') {     // a switch, as in the player's gear menu
        element=toggleRow(item.title,item.value,item.checked,apply('compare',!item.checked,id));
        if(tip) element.querySelector('.luxacris-toggle-row').title=tip;
      } else if(item.kind==='delay') {
        // From the delay as last known here, so quick presses add up before the reply arrives.
        const step=item.step;
        element=row(item.title,'',()=>{
          const now=Number(getState().state?.subtitleDelay) || 0;
          const next=step==null ? 0 : Math.max(-60,Math.min(60,Math.round((now+step)*10)/10));
          return apply('subtitleDelay',next,id)();
        },null);
      } else continue;
      if(tip && item.kind!=='toggle' && item.kind!=='compare') element.title=tip;
      element.dataset.row=item.title;
      menu.appendChild(element);
    }
  }
  function show(next='main') {
    drag?.end();
    ++menuRevision;
    wakeControls();
    page = next;
    menu.replaceChildren();
    const {phase,state,error} = getState();
    subtitleSignature=subtitleState(state);
    qualitySignature=qualityState(state);
    menuChapterSignature=JSON.stringify(state?.chapters);
    menuPhase=phase;
    if(phase==='switching') {
      menu.appendChild(pageNote(switchingNote));
    } else if (page === 'main') {
      // Audio, Picture size and Screenshots (while a video plays) and HDR output: hosts that send their pages
      // (youtube_audio, local_view, display_menu); older ones have none.
      for (const key of [...(menuRow('audio') ? ['audio'] : []),'subtitle','speed','quality',
        ...['view','shots','display'].filter(menuRow),'post','mode']) {
        const setting=row(labels[key],value(key),()=>show(key),key,false,true);
        setting.dataset.setting=key;menu.appendChild(setting);
      }
    } else {
      const model=modelPage(page);
      const route=model ? {title:model.title,parent:pageIds[model.parent] || model.parent} : opened[page];
      menu.appendChild(row(route ? route.title : labels[page],'',()=>show(route ? route.parent : parents[page] || 'main'),'back'));
      if(page==='mode') {
        for(const [mode,name] of [['attached','In the page'],['detached','Detached window']]) {
          // In the page where it cannot run in this browser (shared.js, inPageOff): greyed, saying why (design 10 R6)
          const off=mode==='attached' ? getState().inPageOff : null;
          const option=row(name,off ? off.value : '',async()=>{
            const revision=menuRevision;
            await control('mode',mode);
            if(!menu.hidden && revision===menuRevision) show('main');
          },null,getState().mode===mode);
          option.setAttribute('role','menuitemradio');option.setAttribute('aria-checked',String(getState().mode===mode));
          if(off) {option.disabled=true;option.title=off.tip;}
          menu.appendChild(option);
        }
      } else if (phase==='off') {
        if(page==='quality' && error) menu.appendChild(pageNote(error));
        menu.appendChild(row('Play in the desktop player to use GPU settings','',async()=>{
          const revision=menuRevision;
          await connect(true);
          if(!menu.hidden && revision===menuRevision) show(page);
        }));
      } else if (phase==='opening') {
        menu.appendChild(pageNote('Opening in the desktop player…'));
      } else if(page==='chapters') {
        for(const chapter of state.chapters || []) {
          const option=row(chapter.title,LuxAcris.clock(chapter.start),()=>{
            seekTo(chapter.start);close();chapterButton.focus();
          });
          option.dataset.chapter=String(chapter.start);option.title=chapter.title;
          option.setAttribute('aria-current',String(LuxAcris.chapterAt(state.chapters,state.position)===chapter));
          menu.appendChild(option);
        }
        if(!state.chapters?.length) menu.appendChild(row('No chapters available','',()=>{}));
      } else if(model || hostHas(page) || !['quality','speed','subtitle','subtitleMore'].includes(page)) {
        // A player's page: its copy here while it is the player's, else '…' until it comes; asked for where
        // the host gives it (this host: a page not current here; an older host: the presets pages, the others
        // come with its status).
        if(model) renderModel(page,model);
        else menu.appendChild(row('…','',()=>{}));
        if(state.menuRows ? !model : olderHostGives(page)) control('page',page,page);
      } else {
        const choices = {
          // Only the source's own resolutions (input); the output always fills the player.
          quality:(state.qualities || [{value:0,label:'Auto'}]).map(q=>[q.value,q.label]),
          speed:[.25,.5,.75,1,1.25,1.5,1.75,2,2.5,3,4].map(v=>[v,v===1?'Normal':String(v)]),
          subtitle:(state.subtitleMenu?.primary || [{id:'no',name:'Off'}]).map(t=>[t.id,t.name]),
          subtitleMore:(state.subtitleMenu?.more || []).map(t=>[t.id,t.name])
        }[page];
        const key=page==='subtitleMore'?'subtitle':page;
        for (const [v,name] of choices) {
          const detail=page==='quality' && v===0 && state.videoHeight ? `${state.videoHeight}p` : '';
          const option=row(name,detail,apply(key,v,'main'),null,state[key]===v);
          option.disabled=v===null;
          option.setAttribute('role','menuitemradio');
          option.setAttribute('aria-checked',String(state[key]===v));
          menu.appendChild(option);
        }
        if(page==='subtitle' && state.subtitleMenu?.more?.length)
          menu.appendChild(row('More languages',String(state.subtitleMenu.more.length),()=>show('subtitleMore'),null,false,true));
        // As the player's Subtitles page: Second subtitles, Size and position, Text style, Subtitle delay, Subtitle
        // mode and the slider Brightness in HDR (each where the host sends it).
        for(const [id,glyph] of page==='subtitle' ? subtitleRows : []) {
          const entry=menuRow(id);
          if(!entry) continue;
          const line=row(entry.title,entry.value,()=>open(id,entry.title),glyph,false,true);
          line.dataset.row=entry.title;menu.appendChild(line);
        }
        const white=page==='subtitle' ? state.menuRows?.sub_hdr : null;
        if(white?.kind==='slider') menu.appendChild(stepSlider(white,'display','subtitle')).dataset.row=white.title;
      }
      if(page==='quality' && state) {
        const pending=getState().signinPending,issue=state?.signinIssue;
        const signin=toggleRow('Use my browser sign-in',pending ? 'Waiting…' : issue?.value,!!state?.signedIn,
          ()=>control('signin',!state?.signedIn),null,!!issue?.disabled);
        const button=signin.firstChild;
        button.title=pending ? 'Waiting for the desktop player.' : issue?.tip ||
          'Shares this browser\u2019s YouTube sign-in with the desktop player on this PC, for the streams your account may play. Turning this off tells the player to stop using and delete its sign-in file.';
        button.setAttribute('aria-busy',String(pending));
        if(pending) button.setAttribute('aria-disabled','true');
        menu.appendChild(signin);
      }
    }
    menu.hidden = false;
    positionMenu();
    chapterButton.setAttribute('aria-expanded',String(page==='chapters'));
    menu.setAttribute('aria-label',page==='chapters'?'Chapters':'Lux Acris settings');
    player?.classList.add('luxacris-menu-open');
    const focus=page==='chapters'?menu.querySelector('[aria-current=true]'):null;
    (focus || menu.querySelector('button'))?.focus({preventScroll:true});
    menu.scrollTop=focus ? Math.max(0,focus.offsetTop-(menu.clientHeight-focus.offsetHeight)/2) : 0;
  }
  function close() {drag?.end();++menuRevision;menu.hidden = true;chapterButton.setAttribute('aria-expanded','false');player?.classList.remove('luxacris-menu-open');wakeControls();}
  function positionMenu() {
    if(!player || !timeline.isConnected) return;
    const bottom=Math.max(64,player.getBoundingClientRect().bottom-timeline.getBoundingClientRect().top+12);
    const value=`${bottom}px`;
    if(menu.style.getPropertyValue('--luxacris-menu-bottom')!==value) menu.style.setProperty('--luxacris-menu-bottom',value);
  }
  // CC toggles captions like YouTube. A player with the Subtitle mode row turns them on and off by its own rule,
  // its C's; an older one gets the last track here (else the first available shortcut). Choosing a track lives in
  // Settings > Subtitles/CC; the list only opens here when nothing can be turned on, so the reason is visible.
  function subtitles() {
    const s=current();
    if(!menu.hidden) close();
    if(menuRow('sub_mode')) {forwardKey('captions');return;}
    if(s.subtitle && s.subtitle!=='no') {lastSubtitle=s.subtitle;control('subtitle','no');return;}
    const all=s.subtitleMenu ? [...s.subtitleMenu.primary,...s.subtitleMenu.more] : [];
    const usable=t=>t.id!==null && t.id!=='no';
    const pick=all.find(t=>usable(t) && t.id===lastSubtitle) || all.find(usable);
    if(pick) control('subtitle',pick.id);else show('subtitle');
  }
  function inFullscreen() {return !!document.fullscreenElement || !!player?.classList.contains('ytp-fullscreen');}
  function wakeControls(event) {
    if(event?.type==='pointermove') {
      const point=`${event.clientX},${event.clientY}`;
      if(point===lastPointer) return;
      lastPointer=point;
    }
    const wasIdle=!!player?.classList.contains('luxacris-controls-idle');
    player?.classList.remove('luxacris-controls-idle');
    clearTimeout(idleTimer);
    if(loaded() && getState().mode==='attached' && inFullscreen()) idleTimer=setTimeout(()=>{
      if(!menu.hidden || !preview.element.hidden || scrub || getState().state?.paused || !loaded()) return;
      player?.classList.add('luxacris-controls-idle');
      document.dispatchEvent(new Event('luxacris-layout'));
    },2500);
    // Only a visible change needs new geometry; every page-wide pointer move
    // would otherwise recompute overlay layout.
    if(wasIdle) document.dispatchEvent(new Event('luxacris-layout'));
  }
  for(const event of ['pointermove','pointerdown','keydown','focusin','fullscreenchange'])
    document.addEventListener(event,wakeControls,true);
  function ownsControls() {const view=getState();return view.phase!=='off' && !view.siteAd;}
  function current() {const view=getState();return view.siteAd ? null : view.state;}
  function loaded() {const view=getState();return !view.siteAd && view.phase==='loaded';}
  function canSeek() {const view=getState();return !view.siteAd && view.seekable;}
  const switchingNote='Switching playback… Try again in a moment.';
  function take(event,action) {
    event.preventDefault();event.stopImmediatePropagation();
    if(current()) action();else notify(switchingNote,'opening');
  }
  // The time under the pointer on the seek bar, or the one held before where the bar has no width or the page no
  // playback (a navigation).
  function barTime(event) {
    const rect=timeline.getBoundingClientRect(), duration=getState().state?.duration;
    return rect.width && Number.isFinite(duration) ? Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width)) * duration
      : scrub?.time ?? null;
  }
  // Send only the newest pending value of a rapidly repeated control (drag,
  // key repeat, volume slider). One request per control is in flight at a time; what waits (`queued`) is its newest
  // value, or with `after` one more after those waiting (a seek's steps, in order). `byKey` goes with its value
  // (content.js, control); `as`, the request it is sent as (a seek's step: 'seekBy').
  async function latest(type,value,byKey=false,as=type,after=false) {
    const entry={video:getState().state?.video,value,byKey,as};
    queued.set(type,after ? [...queued.get(type),entry] : [entry]);
    if(sending.has(type)) return;
    sending.add(type);
    try {
      while(queued.has(type)) {
        const waiting=queued.get(type),target=waiting.shift();
        if(!waiting.length) queued.delete(type);
        if(!current() || target.video!==getState().state.video) {queued.delete(type);break;}
        await control(target.as,target.value,undefined,target.byKey);
      }
    } finally {sending.delete(type);}
  }
  function seekTo(position) {
    const duration=getState().state?.duration;
    latest('seek',Math.max(0,duration>0 ? Math.min(duration,position) : position));
  }
  // A forwarded key ('key' action) runs one request at a time per action. Presses meanwhile
  // wait and all run; a held key's repeats wait as one, so nothing keeps running after release.
  const keyWaiting=new Map();
  async function forwardKey(action, repeat) {
    const video=current().video, key=video+':'+action;
    const waiting=keyWaiting.get(key);
    if(waiting!==undefined) {keyWaiting.set(key,repeat ? Math.max(waiting,1) : waiting+1);return;}
    keyWaiting.set(key,0);
    try {
      for(let runs=1;runs>0;runs=keyWaiting.get(key)) {
        keyWaiting.set(key,runs-1);
        if(current()?.video!==video) break;
        await control('key',action);
      }
    } finally {keyWaiting.delete(key);}
  }
  // A step (seconds, signed: the arrows, J, L, the media keys) goes as a step: the player adds it to where the viewer
  // is going, which a key it ran (Home, a chapter, a frame step) may have moved since the page's last status. In the
  // seeks' queue it adds to a time waiting there (the page's own), or to the last step waiting if that goes the same
  // way; a step the other way waits as its own, so the player bounds each at the video's ends in order.
  function seekBy(delta) {
    const waiting=queued.get('seek')?.at(-1);
    if(waiting?.as==='seek') seekTo(waiting.value+delta);
    else if(Math.sign(waiting?.value)===Math.sign(delta)) waiting.value+=delta;
    else latest('seek',delta,false,'seekBy',!!waiting);
  }
  function stepSpeed(direction) {
    const speeds=[.25,.5,.75,1,1.25,1.5,1.75,2,2.5,3,4],speed=getState().state.speed || 1;
    const next=direction>0 ? speeds.find(v=>v>speed+1e-6) : speeds.findLast(v=>v<speed-1e-6);
    control('speed',next ?? speed,undefined,true);     // < and >, YouTube's own speed keys: said also at an end
  }
  function intercept(event) {
    if (!trusted(event) || !ownsControls() || !player?.contains(event.target) || event.target.closest('.luxacris-menu,.luxacris-toggle,.luxacris-chapter-button,.luxacris-info-button')) return;
    if (event.target.closest('.ytp-settings-button')) {
      event.preventDefault();event.stopImmediatePropagation();
      menu.hidden ? show() : close();return;
    }
    let action;
    // Like YouTube, a click on the picture first dismisses an open menu.
    if (!menu.hidden && event.target.matches('video')) {
      event.preventDefault();event.stopImmediatePropagation();close();return;
    }
    if (event.target.closest('.ytp-play-button') || event.target.matches('video')) action=()=>control('pause',!getState().state?.paused);
    if (event.target.closest('.ytp-subtitles-button')) action=subtitles;
    if (event.target.closest('.ytp-fullscreen-button') && getState().mode!=='attached') action=()=>control('fullscreen',!getState().state?.fullscreen);
    // pointerdown/pointerup already seeked; the trailing click must not seek again.
    if (event.target.closest('.luxacris-timeline')) action=()=>{if(!canSeek()) notify(timeline.title);};
    if (action) take(event,action);
  }
  document.addEventListener('click', intercept, true);
  document.addEventListener('dblclick',event=>{
    if(trusted(event) && current() && getState().mode!=='attached' && player?.contains(event.target) && event.target.matches('video')) {
      event.preventDefault();event.stopImmediatePropagation();
      control('fullscreen',!getState().state.fullscreen);
    }
  },true);
  // A press of the primary button on the seek bar belongs to the pointer that made it (scrub; the bar captures that
  // pointer): the thumb and the time follow it, and its release seeks once. Another pointer's press on the bar
  // meanwhile does nothing. A press the browser took back, the capture lost (another window took the mouse), the
  // window's blur, Escape, a move with no button held or another playback (render) ends it with no seek: the bar
  // shows the player's time again.
  const scrubbing=event=>scrub?.id===event.pointerId && trusted(event);
  function endScrub() {if(scrub) {scrub=null;clock();preview.hide();}}
  document.addEventListener('pointerdown', event=>{
    if (trusted(event) && canSeek() && event.target.closest('.luxacris-timeline')) {
      event.preventDefault();event.stopImmediatePropagation();
      if(scrub || event.button!==0) return;
      const {video,playId}=getState().state;
      scrub={id:event.pointerId,video,playId,time:null};scrub.time=barTime(event);
      timeline.setPointerCapture?.(event.pointerId);clock();
    }
  },true);
  // The capture handler hides drag moves from the bar, so it also drives the preview.
  document.addEventListener('pointermove',event=>{
    if(!scrubbing(event)) return;
    if(!event.buttons) {endScrub();return;}
    event.preventDefault();event.stopImmediatePropagation();scrub.time=barTime(event);clock();preview.show(event);
  },true);
  document.addEventListener('pointercancel',event=>{if(scrubbing(event)) endScrub();wakeControls();},true);
  document.addEventListener('lostpointercapture',event=>{if(scrubbing(event)) endScrub();},true);
  window.addEventListener('blur',endScrub);
  document.addEventListener('keydown',event=>{if(event.key==='Escape') endScrub();},true);
  document.addEventListener('pointerup', event=>{
    if(!scrubbing(event)) return;
    event.preventDefault();event.stopImmediatePropagation();
    const target=barTime(event);scrub=null;
    if(canSeek() && target!==null) latest('seek',target);
    clock();
    if(!event.target.closest?.('.luxacris-timeline')) preview.hide();
  },true);
  // YouTube uses legacy mouse handlers as well as pointer handlers.
  document.addEventListener('mousedown',event=>{if(canSeek() && event.target.closest('.luxacris-timeline')){event.preventDefault();event.stopImmediatePropagation();}},true);
  // The key YouTube would act on. A non-Latin layout (Russian, Greek, ...) types another
  // character on the same physical key; YouTube's shortcuts still work there, so ours go by
  // the physical key (event.code) whenever the typed character is not plain ASCII.
  function keyName(event) {
    const key=event.key || '';
    if(key.length!==1) return key;
    if(/^[\x20-\x7e]$/.test(key)) return key.toLowerCase();
    const code=/^(?:Key([A-Z])|Digit(\d)|Numpad(\d))$/.exec(event.code || '');
    if(code) return (code[1] || code[2] || code[3]).toLowerCase();
    if(event.shiftKey && event.code==='Comma') return '<';
    if(event.shiftKey && event.code==='Period') return '>';
    return key.toLowerCase();
  }
  // AZERTY and other layouts type & " ' ( - _ on the digit row without Shift (keyName already
  // gives the digit for é, è, ç, à): such a key acts as its digit where no key takes the typed
  // character (& jumps to 10 %), alone or with Ctrl or Alt. Shift types the digit there itself,
  // and Ctrl+Alt is AltGr.
  function digitRow(key, event) {
    const digit=/^Digit(\d)$/.exec(event.code || '');
    if(!digit || digit[1]===key || event.shiftKey || event.metaKey || (event.ctrlKey && event.altKey)) return null;
    return digit[1];
  }
  // A button clicked with the mouse keeps the focus. Space then plays or pauses, as on
  // YouTube, instead of pressing that button again (on the switch: turning Lux Acris off).
  // How the focus arrived is recorded when it arrives: :focus-visible cannot tell at keydown,
  // since Chromium marks a clicked button focus-visible as soon as a key is pressed. Focus that
  // moves anywhere else (Tab, a script) forgets the click, so a button reached from the
  // keyboard keeps Space and Enter for itself.
  let pointerFocus=null;
  window.addEventListener('pointerdown',event=>{
    const origin=event.composedPath?.()[0]?.closest ? event.composedPath()[0] : event.target;
    pointerFocus=origin?.closest?.('button,[role=button]') || null;
  },true);
  window.addEventListener('focusin',event=>{if(event.target!==pointerFocus) pointerFocus=null;},true);
  // Space's keyup on the switch: it pressed on keydown, so the browser never presses it again
  // and the page never sees the key.
  window.addEventListener('keyup',event=>{
    if(!trusted(event) || event.key!==' ') return;
    const origin=event.composedPath?.()[0]?.closest ? event.composedPath()[0] : event.target;
    if(origin?.closest?.('.luxacris-toggle')) {event.preventDefault();event.stopImmediatePropagation();}
  },true);
  // Window capture runs before every listener of the page, so YouTube's own shortcut
  // handlers cannot consume a key first.
  window.addEventListener('keydown',event=>{
    if(!trusted(event)) return;
    // Open shadow roots retarget events to their host; test the real origin.
    const origin=event.composedPath?.()[0]?.closest ? event.composedPath()[0] : event.target;
    if (!origin?.closest || origin.isContentEditable ||
        (origin.closest('input,textarea,select,[contenteditable]:not([contenteditable=false]),[role=textbox]')
         && !origin.matches('.luxacris-step-range'))) return;   // a step slider leaves Up, Down and Escape to the menu
    const key=keyName(event);
    const button=origin.closest('button,[role=button]');
    const {phase,state}=getState();
    const mouseSpace=key===' ' && menu.hidden && phase!=='off' && !!button && button===document.activeElement && button===pointerFocus;
    // Space and Enter on the switch reached from the keyboard turn it, once for a held key: the
    // switch presses itself on the keydown. The browser would press it on Space's keyup, which a
    // page's own handlers can cancel (on YouTube's pages Space did nothing), and on every repeat
    // of a held Enter.
    const toggle=origin.closest('.luxacris-toggle');
    if(toggle && [' ', 'Enter'].includes(event.key) && !mouseSpace) {
      event.preventDefault();event.stopImmediatePropagation();
      if(!event.repeat) press(toggle);
      return;
    }
    // Space on a clicked button belongs to playback, including while the player opens.
    if(mouseSpace) {
      event.preventDefault();event.stopImmediatePropagation();
      if(event.ctrlKey || event.altKey || event.metaKey) return;
    }
    if (!ownsControls()) return;
    // Arrow keys belong to a focused widget that uses them (YouTube's volume slider, chips, listboxes).
    if (['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key) &&
        origin.closest('[role=slider]:not(.luxacris-timeline),[role=listbox],[role=tablist],[role=radiogroup],[role=menu]:not(.luxacris-menu),[role=menubar],[role=tree],[role=grid]')) {
      if(origin.closest('.ytp-volume-panel')) soundKey(keyCombo(key,event),event);    // Up and Down there too
      return;
    }
    // Space/Enter should activate a focused button, including YouTube account
    // actions and the gear, rather than becoming a global playback shortcut.
    if([' ', 'Enter'].includes(event.key) && event.target.closest('button,[role=button]') && !mouseSpace) {
      if(player?.contains(event.target) && event.target.closest('button')) event.stopImmediatePropagation();
      return;
    }
    if (!menu.hidden && event.key==='Escape') {close();(page==='chapters'?chapterButton:player?.querySelector('.ytp-settings-button'))?.focus();event.preventDefault();event.stopImmediatePropagation();return;}
    // ArrowRight opens a switch row's options; ArrowLeft returns to the previous page.
    if (!menu.hidden && ['ArrowLeft','ArrowRight'].includes(event.key) && menu.contains(document.activeElement)
        && !document.activeElement.matches('.luxacris-step-range')) {   // a step slider's own keys
      const target=event.key==='ArrowRight' ? document.activeElement.closest('.luxacris-split')?.querySelector('.luxacris-more')
        : page!=='main' && page!=='chapters' ? menu.querySelector('button') : null;
      if(target) {press(target);event.preventDefault();event.stopImmediatePropagation();return;}
    }
    if (!menu.hidden && ['ArrowUp','ArrowDown'].includes(event.key)) {
      const rows=[...menu.querySelectorAll('button:not(:disabled),.luxacris-step-range')];
      const index=rows.indexOf(document.activeElement);
      rows[(index+(event.key==='ArrowDown'?1:-1)+rows.length)%rows.length]?.focus();
      event.preventDefault();event.stopImmediatePropagation();return;
    }
    if(!menu.hidden) {
      if(origin.matches('.luxacris-step-range') && ['ArrowLeft','ArrowRight','PageUp','PageDown','Home','End',' ','Enter'].includes(key)) return;
      if(['ArrowLeft','ArrowRight',' ','Enter'].includes(key)) {event.preventDefault();event.stopImmediatePropagation();return;}
      if(key==='Tab') return;
    }
    if(event.metaKey) return;
    const row=digitRow(key,event), bindings=state || {};
    const action=pageKeyAction(key,event,bindings) || (row && pageKeyAction(row,event,bindings));
    if(action) take(event,action);
    else soundKey(keyCombo(key,event),event);
  },true);
  // The player's keys come with its status ('keys': key -> action, player_ui.KEY_TABLE as the
  // window binds it). Hosts before it send none: these are the keys the page always had.
  const pageKeys={' ':'pause',k:'pause',b:'compare',f:'fullscreen',c:'captions',
    ArrowLeft:'back_5',ArrowRight:'forward_5',j:'back_10',l:'forward_10',Home:'start_over'};
  for(let n=0;n<10;n++) pageKeys[n]='seek_percent';
  // What the host runs with the window's own callback and OSD text (browser_protocol.PAGE_KEY_ACTIONS).
  const forwardedKeys=['start_over','previous_chapter','next_chapter','previous_frame','next_frame','speed_down',
    'speed_up','speed_reset','mute','next_audio','captions','next_subtitles','second_subtitles','subtitles_earlier',
    'subtitles_later','subtitles_larger','subtitles_smaller','subtitles_higher','subtitles_lower','compare','screenshot',
    'screenshot_plain','screenshot_pair','picture_size'];
  // The table's name of a key: modifiers first; Shift only before a letter or a named key
  // (a shifted character such as < is its own key). A symbol typed with AltGr, which Windows reports with Ctrl and
  // Alt ([ and ] on German, Swiss and Nordic layouts), is that symbol, as in the player's window
  // (local_features.key_id); a letter or a digit with Ctrl+Alt stays a combination.
  function keyCombo(key, event) {
    const named=key.length>1 || /^[a-z]$/.test(key);
    const altgr=!named && !/^\d$/.test(key) && !!event.getModifierState?.('AltGraph');
    return `${event.ctrlKey && !altgr ? 'Ctrl+' : ''}${event.altKey && !altgr ? 'Alt+' : ''}${event.shiftKey && named ? 'Shift+' : ''}${key}`;
  }
  // Which player action a key runs while native playback is current, or null (the key stays
  // the page's). `key` is keyName(event).
  function pageKeyAction(key, event, s) {
    const origin=event.composedPath?.()[0]?.closest ? event.composedPath()[0] : event.target;
    const attached=getState().mode==='attached';
    const combo=keyCombo(key,event);
    if(combo==='m') return null;  // YouTube applies its own mute to videos and ads.
    // YouTube's speed keys and End stay the page's own; Escape leaves the detached window's full screen.
    const extras={'<':()=>stepSpeed(-1),'>':()=>stepSpeed(1),
      Escape:!attached && s.fullscreen ? ()=>control('fullscreen',false) : null};
    if(s.duration>0 && player?.contains(origin)) extras.End=()=>seekTo(s.duration);
    const forward=!!(s.keys && typeof s.keys==='object');   // this host also takes the 'key' action
    const action=(forward ? s.keys : pageKeys)[combo];
    if(!action) return extras[combo] || null;
    // Key repeat coalesces through latest(); an unknown/live duration never clamps a seek to 0.
    const local={pause:()=>control('pause',!s.paused),
      back_5:()=>seekBy(-5),forward_5:()=>seekBy(5),back_10:()=>seekBy(-10),forward_10:()=>seekBy(10),
      back_60:()=>seekBy(-60),forward_60:()=>seekBy(60),
      // YouTube's 0-9 jump to tenths; otherwise they would seek the held browser video.
      seek_percent:s.duration>0 ? ()=>seekTo(s.duration*Number(key)/10) : null,
      captions:subtitles,info:()=>control('info',!s.info),
      fullscreen:attached ? null : ()=>control('fullscreen',!s.fullscreen),   // YouTube owns browser fullscreen
      // Home only from inside the player: elsewhere it scrolls the page.
      start_over:s.duration>0 && player?.contains(origin) ? (forward ? ()=>forwardKey('start_over',event.repeat) : ()=>seekTo(0)) : null};
    if(!forward) local.compare=()=>control('compare',!s.compare);
    if(action in local) return local[action];       // null: not here (YouTube's, or not from this focus)
    if(forward && forwardedKeys.includes(action)) return ()=>forwardKey(action,event.repeat);
    return null;    // volume and theater stay YouTube's
  }
  document.addEventListener('click',event=>{if(!event.target.closest('.luxacris-menu,.ytp-settings-button,.luxacris-row,.luxacris-chapter-button')) close();});
  // YouTube's sound, {level, muted}, as its player holds it (page-audio.js; never its slider, which shows 0 while
  // muted): `seen`, as last read or written; `ownSound`, YouTube's own while the picture holds its controls (showSound to
  // putBackSound), read the first time, then each move the viewer makes on those controls, exactly.
  let slider=null, muteButton=null, seen=null, ownSound=null;
  const muteLabel=()=>muteButton?.getAttribute('aria-label');
  // YouTube's player through page-audio.js: its sound set where given (a whole level, a mute, either left out) and
  // read, the answer its sound before, or null without its player; `seen` what it holds then.
  function youtube(sound={}) {
    const ask=detail=>{
      let answer=null;
      const take=event=>{try {answer=JSON.parse(event.detail);} catch {}};
      document.addEventListener('luxacris-sound',take);
      document.dispatchEvent(new CustomEvent('luxacris-sound-set',{detail:JSON.stringify(detail)}));
      document.removeEventListener('luxacris-sound',take);
      return answer;
    };
    const before=ask(sound);
    if(before) seen=Object.keys(sound).length ? ask({}) : before;
    return before;
  }
  // The control of YouTube's the viewer used last: its slider (a pointer or a key on it), else its mute button or M.
  let used=null;
  document.addEventListener('pointerdown',event=>{
    if(LuxAcris.trusted(event)) used=event.target.closest?.('.ytp-volume-panel') ? 'slider' : 'other';
  },true);
  document.addEventListener('keydown',event=>{
    if(LuxAcris.trusted(event)) used=event.target.closest?.('.ytp-volume-panel') ? 'slider' : 'other';
  },true);
  // YouTube's own sound keys, which the page leaves to it: Up and Down set the level, M the mute. A press owns the
  // change YouTube makes with it, from its keydown (the page's first handler, before anything is stopped) until that
  // change is seen, or until the next task where it made none (sendSound).
  const soundKeys={ArrowUp:true,ArrowDown:true,m:false};
  let keyed=null;
  function soundKey(combo,event) {
    if(!(combo in soundKeys)) return;
    const pending=keyed={level:soundKeys[combo],event};
    setTimeout(()=>{if(keyed===pending) landKey();});
  }
  function landKey() {const {level,event}=keyed;keyed=null;sendSound(level,event);}
  function observe() {if(keyed) landKey();else sendSound(used==='slider');}
  // A change of YouTube's sound, as the control that made it. A level control (its slider, Up, Down) sets the volume,
  // with the unmute YouTube makes with it; a mute press (its mute button, M, any other control that changed the mute)
  // the mute alone: while the picture holds YouTube's controls the level YouTube moved with it (its unmute raises a low
  // level to 5) is written back. Either is the viewer's YouTube choice too (`ownSound`). A change with no key is sent
  // where YouTube's player differs from what was last seen or written (not the extension's own write, nor the slider's
  // display). A key YouTube took (it changed the sound, or kept the key from the page at an end of the range) sends
  // its own setting, changed or not, for the player to say on the picture as its own key's.
  function sendSound(level, key=null) {
    const before=seen, now=youtube();
    if(!before || !now) return;
    const muted=now.muted!==before.muted, changed=muted || now.level!==before.level;
    const byKey=!!key && (changed || key.defaultPrevented), mutePress=byKey && !level;
    if(!changed && !byKey) return;
    if(muted || mutePress) {
      if(muted && ownSound) {
        ownSound={...ownSound,muted:now.muted};
        if(!level) youtube({level:before.level});
      }
      if(getState().siteAd) control('mute',now.muted);
      else if(current() && (mutePress || now.muted!==(queued.get('mute')?.[0].value ?? current().muted)))
        latest('mute',now.muted,mutePress);
      if(!level) return;
    }
    if(ownSound) ownSound={...ownSound,level:now.level};
    const volume=LuxAcris.playerVolume(now.level/100);
    if(current() && (byKey || volume!==(queued.get('volume')?.[0].value ?? current().volume))) latest('volume',volume,byKey);
  }
  const volumeChanges=new MutationObserver(observe), muteChanges=new MutationObserver(observe);
  function mount() {
    const next = document.querySelector('#movie_player');
    if(player!==next) player?.classList.remove('luxacris-native-active','luxacris-attached','luxacris-controls-idle');
    if (!next) {player=null;return;}
    player = next;
    const button=player.querySelector('.ytp-mute-button button,button.ytp-mute-button');
    if(muteButton!==button) {
      muteChanges.disconnect();muteButton=button;
      if(button) muteChanges.observe(button,{attributes:true,attributeFilter:['aria-label']});
    }
    const volume=player.querySelector('.ytp-volume-panel[aria-valuenow]');
    if(slider!==volume) {
      volumeChanges.disconnect();slider=volume;
      if(slider) volumeChanges.observe(slider,{attributes:true,attributeFilter:['aria-valuenow']});
    }
    // In the page (attached), the desktop player's picture takes the video's place from the first
    // handoff frame, also while it starts. Failure/release removes it through render().
    const owned=ownsControls();
    player.classList.toggle('luxacris-native-active',owned);
    player.classList.toggle('luxacris-attached',owned && getState().mode==='attached');
    const bottom=player.querySelector('.ytp-chrome-bottom');
    if(bottom && timeline.parentElement!==bottom) bottom.prepend(timeline);
    if(bottom) preview.mount(player,timeline);
    const left=player.querySelector('.ytp-left-controls');
    if(left && timeDisplay.parentElement!==left) {
      const nativeTime=left.querySelector('.ytp-time-display:not(.luxacris-time)');
      if(nativeTime) nativeTime.before(timeDisplay);else left.appendChild(timeDisplay);
    }
    if(left && chapterButton.parentElement!==left) timeDisplay.after(chapterButton);
    const controls = player.querySelector('.ytp-right-controls');
    if (controls && toggle.parentElement !== controls) controls.prepend(toggle);
    const captionsButton=controls?.querySelector('.ytp-subtitles-button');
    if (captionsButton && infoButton.nextElementSibling!==captionsButton) captionsButton.before(infoButton);
    if (menu.parentElement !== player) player.append(menu,note);
    if(!menu.hidden) positionMenu();
    // YouTube measures and animates its own settings panels. Adding rows to
    // those panels leaves their measured height and submenus broken when off.
    // The player's settings live exclusively in our menu while playback is enabled.
  }
  // Unchanged text is not rewritten: each write is a mutation for the page-wide observer.
  function setText(element,text) {if(element.textContent!==text) element.textContent=text;}
  function override(element,attributes) {
    const original=originals.get(element) || {};
    for(const [name,value] of Object.entries(attributes)) {
      if(!(name in original)) original[name]=element.getAttribute(name);
      if(element.getAttribute(name)!==value) element.setAttribute(name,value);
    }
    originals.set(element,original);
  }
  function restore(element) {
    const original=originals.get(element);
    if(!original) return;
    for(const [name,value] of Object.entries(original))
      if(value===null) element.removeAttribute(name);else element.setAttribute(name,value);
    originals.delete(element);
  }
  // `message`: the note's new text ('' hides it; undefined keeps it), gone after 5 s. One `failed` (a playback
  // the desktop player could not go on with) is an error and stays until it is closed or another takes its place.
  function render(message, failed=false) {
    mount();
    syncInfo();
    const {active,switching,phase,state}=getState();
    const playbackKey=[phase,getState().mode,state?.paused,inFullscreen()].join(':');
    if(playbackKey!==lastPlaybackKey) {lastPlaybackKey=playbackKey;wakeControls();}
    if(scrub && (state?.video!==scrub.video || state?.playId!==scrub.playId)) endScrub();
    if(phase!=='loaded' || state.paused || !inFullscreen()) player?.classList.remove('luxacris-controls-idle');
    const chapters=loaded() ? state.chapters || [] : [];
    const chapter=LuxAcris.chapterAt(chapters,state?.position || 0);
    chapterButton.hidden=!chapters.length;
    setText(chapterTitle,chapter?.title || 'Chapters');
    chapterButton.title=chapter?`${LuxAcris.clock(chapter.start)} · ${chapter.title}`:'Chapters';
    chapterButton.setAttribute('aria-label',chapter?`Chapters: ${chapter.title}`:'Chapters');
    const signature=JSON.stringify([state?.video,state?.duration,chapters]);
    if(signature!==chapterSignature) {
      chapterSignature=signature;chapterMarkers.replaceChildren();
      for(const c of chapters) if(c.start>0 && c.start<state.duration) {
        const marker=document.createElement('span');marker.className='luxacris-chapter-marker';
        marker.style.left=`${c.start/state.duration*100}%`;chapterMarkers.appendChild(marker);
      }
    }
    if(!menu.hidden && page==='chapters') {
      if(!chapters.length) close();
      else if(menuChapterSignature!==JSON.stringify(chapters)) show('chapters');
      else for(const item of menu.querySelectorAll('[data-chapter]'))
        item.setAttribute('aria-current',String(Number(item.dataset.chapter)===chapter?.start));
    }
    toggle.setAttribute('aria-checked',String(active));toggle.disabled=switching;
    toggle.setAttribute('aria-busy',String(switching));
    toggle.title = switching?'Switching playback…':active?'Playing in the desktop player · switch off to return to YouTube':'Play in the desktop player · GPU processing';
    if(!menu.hidden && ['subtitle','subtitleMore'].includes(page) && loaded() &&
       subtitleSignature!==subtitleState(state)) show(page);
    const qualityChanged=!menu.hidden && page==='quality' && qualitySignature!==qualityState(state);
    // What runs changed (an Auto pick, a resize, a fallback): re-render the open page, keeping focus.
    const model=!menu.hidden && loaded() ? modelPage(page) : null;
    if((!menu.hidden && menuPhase!==phase) || qualityChanged || (model && JSON.stringify(model)!==pageSignature && !menu.querySelector('.luxacris-step-range[data-held]'))) {
      const active=menu.contains(document.activeElement) ? document.activeElement : null;
      const focused=active?.querySelector('.luxacris-name')?.textContent;
      const slider=active?.matches('.luxacris-step-range') ? active.closest('[data-row]')?.dataset.row : null;
      reshow(page,focused,slider);
    }
    for(const setting of menu.querySelectorAll('[data-setting]'))
      setting.querySelector('.luxacris-value').textContent=value(setting.dataset.setting);
    const fullscreen=player?.querySelector('.ytp-fullscreen-button');
    const play=player?.querySelector('.ytp-play-button'),cc=player?.querySelector('.ytp-subtitles-button');
    if(fullscreen && (!loaded() || getState().mode==='attached')) restore(fullscreen);
    if(cc && !loaded()) restore(cc);
    if(message!==undefined) {
      clearTimeout(noteTimer);note.hidden=!message;noteMessage=!!message;noticeShown=null;
      if(message && failed) {
        noteText.textContent=`Error: ${message}`;note.dataset.kind='error';
        note.replaceChildren(noteMark,noteText,...noteActions);
      } else {
        note.textContent=message;delete note.dataset.kind;
        if(message) noteTimer=setTimeout(()=>{noteMessage=false;showNotice();},5000);
      }
    }
    showNotice();
    timeline.setAttribute('aria-disabled',String(!canSeek()));
    timeline.title=canSeek() ? '' : loaded() ? 'The video duration is unknown.' : 'Waiting for the desktop player’s timeline.';
    if(!canSeek()) preview.hide();
    if(!loaded()) {
      setText(timeDisplay,'— / —');
      timelineFill.style.transform='scaleX(0)';timelineThumb.style.left='0%';
      timeline.setAttribute('aria-valuenow','0');timeline.setAttribute('aria-valuemax','0');
      timeline.setAttribute('aria-valuetext',timeline.title);
    }
    const transport=current();
    if(play && !ownsControls()) restore(play);
    if(play && ownsControls()) {
      const title=transport ? (state.paused?'Play (k)':'Pause (k)') : switchingNote;
      override(play,{'aria-label':title,title});
      const icon=transport ? (state.paused?'play':'pause') : 'timer-outline';
      let img=play.querySelector('.luxacris-transport-icon');
      if(!img){img=asset(icon,'luxacris-transport-icon');play.appendChild(img);}
      const url=chrome.runtime.getURL(`icons/${icon}.png`);if(img.src!==url)img.src=url;
    }
    if (loaded()) {
      clock();
      // aria-pressed for assistive tech; the visible state is our own marker,
      // since YouTube's newer control bar no longer draws it from aria-pressed.
      const captions=!!state.subtitle && state.subtitle!=='no';
      if(cc) override(cc,{'aria-pressed':String(captions),'data-luxacris-cc':captions?'on':'off'});
      if(fullscreen && getState().mode!=='attached')
        override(fullscreen,{title:state.fullscreen?'Exit full screen (f)':'Full screen (f)'});
    }
  }
  // The time display and timeline from the player's live position: render() and content.js's
  // 200 ms tick. Unchanged values are not rewritten (setText, setAttribute of equal strings).
  function clock() {
    if(!loaded()) return;
    const state=getState().state;
    const duration=Number.isFinite(state.duration)?state.duration:0;
    const position=scrub?.time ?? LuxAcris.livePosition(state);
    const ratio=duration?Math.max(0,Math.min(1,position/duration)):0;
    const chapter=LuxAcris.chapterAt(state.chapters || [],position);
    setText(timeDisplay,`${LuxAcris.clock(position)} / ${LuxAcris.clock(duration)}`);
    const fill=`scaleX(${ratio})`,left=`${ratio*100}%`;
    if(timelineFill.style.transform!==fill) timelineFill.style.transform=fill;
    if(timelineThumb.style.left!==left) timelineThumb.style.left=left;
    const values=[['aria-valuenow',String(Math.floor(position))],['aria-valuemax',String(Math.floor(duration))],
      ['aria-valuetext',timeline.title || `${LuxAcris.clock(position)} of ${LuxAcris.clock(duration)}${chapter?' · '+chapter.title:''}`]];
    for(const [name,text] of values) if(timeline.getAttribute(name)!==text) timeline.setAttribute(name,text);
  }
  // Shown only for a host that reports the overlay (older players have no info action).
  function syncInfo() {
    const state=getState().state;
    const shown=loaded() && typeof state?.info==='boolean';
    if(infoButton.hidden===shown) infoButton.hidden=!shown;
    const pressed=String(shown && state.info);
    if(infoButton.getAttribute('aria-pressed')!==pressed) infoButton.setAttribute('aria-pressed',pressed);
  }
  // The desktop player's sound shown on YouTube's controls, where the picture takes them in the page: the whole
  // level YouTube holds at or above its volume (LuxAcris.pageLevel) and its mute. The first time, YouTube's own sound
  // is read, to be put back.
  function showSound(volume,muted) {
    if(!ownSound) ownSound=youtube();
    youtube({level:LuxAcris.pageLevel(volume),muted});
  }
  // YouTube's own sound back on its player, at each moment its own player plays instead (content.js: the switch off,
  // the return, the page going away, an ad or a next video before the follow); a next take reads it afresh.
  function putBackSound() {
    const sound=ownSound;
    ownSound=null;
    if(sound) youtube(sound);
  }
  // YouTube's sound as its player holds it, {level, muted}, or null (a handoff takes it).
  const youtubeSound=()=>youtube();
  return {mount,render,close,youtubeSound,muteLabel,clock,shown,received,showSound,putBackSound,seekTo,seekBy};
};
