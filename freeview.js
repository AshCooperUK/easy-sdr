"use strict";
(()=>{
  const panel=byId("freeview"), video=byId("tvVideo"), menu=byId("tvChannels");
  const mode=byId("tvMode");
  let amateur=false, lastAmateur=null;
  const scanButton=byId("tvScan"), status=byId("tvStatus"), progress=byId("tvProgress");
  const wheel=byId("tvDrum"), meter=byId("tvMeter"), overlay=byId("tvOverlay");
  const retry=byId("tvRetry"), full=byId("tvFull"), level=byId("tvVolume"), mute=byId("tvMute");
  controlIcon("tvFull","fullscreen","Fullscreen");
  controlIcon("tvGuideOpen","guide","TV guide");
  for(let i=0;i<11;i++){
    const bar=document.createElement("i");
    bar.style.height=(4+i*1.25)+"px";
    meter.append(bar);
  }
  let signalTimer;
  function reception(sample) {
    clearTimeout(signalTimer);
    meter.hidden=!sample?.total;
    if(meter.hidden) return;
    signalTimer=setTimeout(()=>reception(null),3500);
    const loss=sample.bad/sample.total, clean=100*(1-loss);
    const quality=sample.gap?"USB gap":!loss?"100%":clean>99.99?">99.99%":clean.toFixed(2)+"%";
    const detail=["Live TV · "+quality+(sample.gap?"":" usable transport data")];
    if(Number.isFinite(sample.rf)) detail.push("RF at tuning "+sample.rf+"%");
    if(Number.isFinite(sample.snr)) detail.push("SNR at tuning "+sample.snr.toFixed(1)+" dB");
    meter.title=detail.join(" · ");
    meter.setAttribute("aria-valuetext",meter.title);
    meter.setAttribute("aria-valuenow",clean.toFixed(3));
    meter.dataset.value=quality;
    meter.dataset.state=sample.gap?"gap":loss>=.01?"poor":loss?"fair":"clean";
    [...meter.children].forEach((bar,i)=>bar.classList.toggle("on",!sample.gap && i<Math.round(clean*.11)));
  }
  function show(state,message,button="") {
    byId("tvBadge").textContent=state;
    overlay.hidden=!message;
    overlay.classList.toggle("waiting",state==="BUSY");
    byId("tvOccupants").hidden=byId("tvAuto").hidden=state!=="BUSY";
    overlay.classList.toggle("paused",state==="PAUSED");
    status.textContent=message;
    retry.hidden=!button;
    retry.textContent=button;
    full.disabled=!!message;
  }
  const quick=byId("tvQuick"), editor=byId("tvQuickDialog"), form=byId("tvQuickForm");
  const slot=byId("tvQuickSlot"), choice=byId("tvQuickChannel"), clear=byId("clearTVQuick");
  let favourites=null, saving=false;
  function shortcut(k) {
    return channels.find(c=>c.sid===favourites?.[k]);
  }
  function renderQuick() {
    quick.hidden=amateur || !favourites || !channels.length;
    if(quick.hidden) return;
    [...quick.children].forEach((button,k)=>{
      const c=shortcut(k), key="F"+(k+1);
      button.disabled=menu.disabled;
      button.classList.toggle("empty",!c);
      button.firstChild.textContent=c?c.name:"+ "+key;
      button.lastChild.textContent=c?key+(c.number?" · CH "+pad(c.number):""):
        favourites[k]?"Unavailable":"Assign";
      button.title=key+" · "+(c?.name||"Assign")+" · Hold to edit";
      button.setAttribute("aria-label",key+" "+(c?.name||"Assign TV favourite"));
      if(c) button.setAttribute("aria-pressed",c===channels[menu.selectedIndex]);
      else button.removeAttribute("aria-pressed");
    });
  }
  function quickOptions() {
    const k=slot.selectedIndex;
    choice.selectedIndex=channels.indexOf(shortcut(k) || channels[menu.selectedIndex]);
    clear.disabled=!favourites[k];
    byId("tvQuickError").textContent="";
  }
  function edit(k) {
    slot.replaceChildren(...favourites.map((sid,i)=>new Option("F"+(i+1)+" · "+
      (shortcut(i)?.name || (sid?"Unavailable":"Unassigned")),i+1)));
    slot.selectedIndex=k;
    choice.replaceChildren(...channels.map((c,i)=>new Option(menu.options[i].text,c.sid)));
    quickOptions();
    editor.showModal();
  }
  function recall(k) {
    const c=shortcut(k);
    if(!c) edit(k);
    else if(c!==channels[menu.selectedIndex] || !incoming) select(channels.indexOf(c));
  }
  for(let k=0;k<4;k++) {
    const button=document.createElement("button");
    button.innerHTML="<span></span><small></small>";
    button.dataset.key=k+1;
    button.setAttribute("aria-description","Hold to edit this quick TV favourite");
    bindQuickButton(button,k,edit,recall,()=>panel.open&&!amateur&&!editor.open&&!menu.disabled);
    quick.append(button);
  }
  function busy(value) {
    saving=value;
    for(const el of form.elements) el.disabled=value;
    if(!value) clear.disabled=!favourites?.[slot.selectedIndex];
  }
  function saveShortcut(sid) {
    if(saving || tv?.readyState!==WebSocket.OPEN) return;
    busy(true);
    tv.send(JSON.stringify({action:"favourite",serial,slot:Number(slot.value),sid}));
  }
  slot.onchange=quickOptions;
  form.onsubmit=e=>{e.preventDefault();saveShortcut(Number(choice.value))};
  clear.onclick=()=>saveShortcut(null);
  byId("cancelTVQuick").onclick=()=>editor.close();
  editor.oncancel=e=>{if(saving)e.preventDefault()};

  const guide=byId("tvGuide"), guideList=byId("tvGuideList"), guideOpen=byId("tvGuideOpen");
  const ukTime=new Intl.DateTimeFormat("en-GB",{hour:"2-digit",minute:"2-digit",timeZone:"Europe/London"});
  let programmes={},guideTimer;
  const eventTime=event=>ukTime.format(event[0]*1000)+"–"+ukTime.format(event[1]*1000);
  function programmeCell(cell,event,period) {
    const time=event?eventTime(event):"";
    const title=event?event[2]:"No listing";
    const detail=document.createElement("small");
    const label=document.createElement("span");
    label.className="period";
    label.textContent=period+(time?" · ":"");
    detail.append(label,time);
    cell.replaceChildren(detail,title);
    return period+" "+time+" "+title;
  }
  function refreshGuide() {
    if(amateur) {
      byId("tvNow").hidden=true;
      return;
    }
    const now=Date.now()/1000;
    const channel=channels[menu.selectedIndex];
    const onAir=c=>programmes[c?.sid]?.find(e=>e && e[0]<=now && now<e[1]);
    const current=onAir(channel);
    channels.forEach((c,i)=>{
      const programme=onAir(c);
      const label=(c.number?c.number+" · ":"")+c.name+(programme?" – "+programme[2]:"");
      if(menu.options[i].textContent!==label) menu.options[i].textContent=label;
    });
    for(const row of wheel.children) {
      const item=channels[row.dataset.index];
      const detail=row.querySelector(".tvProgramme");
      if(!detail || !item) continue;
      const programme=onAir(item);
      const text=programme?.[2]||"";
      if(detail.textContent!==text) detail.textContent=text;
      row.title=item.name+(text?" – "+text:"");
    }
    if(channel) wheel.setAttribute("aria-valuetext",menu.selectedOptions[0].text);
    const line=byId("tvNow");
    line.hidden=!channel;
    const title=current?.[2] || (channel && programmes[channel.sid]?"No current listing":"Waiting for listings…");
    const times=current?eventTime(current):"";
    if(byId("tvNowTitle").textContent!==title || byId("tvNowTime").textContent!==times) {
      byId("tvNowTitle").textContent=title;
      byId("tvNowTime").textContent=times;
      line.title=current?title+" · "+times:"";
    }
    if(!guide.open) return;
    byId("tvGuideTime").textContent=ukTime.format(now*1000);
    let listed=0;
    channels.forEach((c,i)=>{
      let row=guideList.children[i];
      if(!row) {
        row=document.createElement("button");
        row.innerHTML='<span class="guideStation"><small></small><span></span></span><span></span><span></span>';
        row.onclick=()=>{
          if(menu.disabled) return;
          guide.close();
          if(i!==menu.selectedIndex || !incoming) select(i);
        };
        guideList.append(row);
      }
      const events=(programmes[c.sid]||[]).filter(e=>e && e[1]>now);
      const current=events.find(e=>e[0]<=now), next=events.find(e=>e[0]>now);
      if(current || next) listed++;
      row.disabled=menu.disabled;
      const active=i===menu.selectedIndex;
      const key=JSON.stringify([c.name,c.number,active,current,next]);
      if(row.dataset.listing===key) return;
      row.dataset.listing=key;
      row.setAttribute("aria-current",active);
      const number=c.number?pad(c.number):"";
      row.firstChild.firstChild.textContent=number+(active?" · Live":"");
      row.firstChild.lastChild.textContent=c.name;
      const a=programmeCell(row.children[1],current,"Now");
      const b=programmeCell(row.children[2],next,"Next");
      row.setAttribute("aria-label",[number,c.name,a,b].join(". "));
    });
    while(guideList.children.length>channels.length) guideList.lastChild.remove();
    const message=menu.disabled?"Waiting for the receiver…":listed===0?"Waiting for broadcast listings…":
      listed<channels.length?"Listings received for "+listed+" of "+channels.length+" channels · UK time":
      "Select a channel to watch · UK time";
    if(byId("tvGuideStatus").textContent!==message) byId("tvGuideStatus").textContent=message;
  }
  guideOpen.onclick=()=>{
    guide.showModal();
    refreshGuide();
    guideList.children[menu.selectedIndex]?.scrollIntoView({block:"center"});
  };
  byId("tvGuideClose").onclick=()=>guide.close();

  function renderChannel() {
    renderQuick();
    const index=menu.selectedIndex, item=channels[index];
    wheel.hidden=!item;
    byId("tvTitle").textContent=item?.name||(amateur?"Amateur TV":"Freeview TV");
    byId("tvSource").textContent=item?(item.hz/1e6).toFixed(3)+" MHz":"";
    if(!item) {refreshGuide();return}
    wheel.setAttribute("aria-valuemin",1);
    wheel.setAttribute("aria-valuemax",channels.length);
    wheel.setAttribute("aria-valuenow",index+1);
    wheel.setAttribute("aria-valuetext",menu.selectedOptions[0].text);
    [...wheel.children].forEach((row,n)=>{
      row.replaceChildren();
      if(channels.length===1 && n!==1) return;
      row.dataset.index=(index+n-1+channels.length)%channels.length;
      const c=channels[row.dataset.index];
      row.title=c.name;
      row.innerHTML='<strong></strong><span><span class="tvStation"></span><span class="tvProgramme"></span></span><small></small>';
      row.firstChild.textContent=c.number?pad(c.number):"—";
      row.querySelector(".tvStation").textContent=c.name;
      row.lastChild.textContent=(c.hz/1e6).toFixed(3);
      row.lastChild.append(Object.assign(document.createElement("em"),{textContent:" MHz"}));
    });
    refreshGuide();
  }
  function audioControls() {
    level.value=Math.round(video.volume*100);
    byId("tvLevel").value=level.value+"%";
    mute.setAttribute("aria-pressed",video.muted);
    controlIcon("tvMute",video.muted?"unmute":"mute",video.muted?"Unmute":"Mute");
  }
  level.oninput=()=>{
    video.volume=level.valueAsNumber/100;
    if(video.volume) video.muted=false;
    audioControls();
  };
  mute.onclick=()=>{video.muted=!video.muted;audioControls()};
  video.onvolumechange=audioControls;
  function togglePlayback() {
    if(!incoming) return;
    if(video.paused) video.play().catch(()=>show("TV","Press play to watch.","Play"));
    else video.pause();
  }
  retry.onclick=()=>incoming?togglePlayback():select(menu.selectedIndex);
  video.onclick=()=>{if(!video.controls) togglePlayback()};
  video.onkeydown=e=>{
    if(!video.controls && (e.key===" " || e.key==="Enter")){
      e.preventDefault();
      togglePlayback();
    }
  };
  video.onpause=()=>{if(incoming && video.currentTime)show("PAUSED","Paused","Play")};
  full.onclick=async()=>{
    try {
      if(video.requestFullscreen) await video.requestFullscreen();
      else video.webkitEnterFullscreen();
    } catch { video.controls=true }
  };
  document.addEventListener("fullscreenchange",()=>{video.controls=document.fullscreenElement===video});
  bindDrum(wheel,()=>({index:menu.selectedIndex,count:channels.length}),
    delta=>{if(!menu.disabled && (delta || !incoming))select(menu.selectedIndex+delta,220)});

  const open=document.createElement("button");
  open.id="openTV";
  open.type="button";
  open.title="Freeview TV";
  open.setAttribute("aria-label",open.title);
  open.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>';
  open.setAttribute("aria-haspopup","dialog");
  open.setAttribute("aria-controls","freeview");
  powerButton.before(open);
  byId("tvBack").after(powerKey("tvPower"));
  updatePower();
  const codec='video/mp4; codecs="avc1.42C01E, mp4a.40.2"';
  let tv=null, channels=[],serial=0,source=null,buffer=null,pending=[],url="",timer;
  let searching=false, incoming=false;
  let retryTimer=0, attempts=0, wantedSid=null;
  function cancelRetry() {
    clearTimeout(retryTimer);
    retryTimer=0;
  }
  function retryLater(message,action) {
    cancelRetry();
    if(!panel.open) return;
    const seconds=2**Math.min(attempts++,3);
    show("RETRY",message+" Retrying in "+seconds+"s…");
    retryTimer=setTimeout(()=>{
      retryTimer=0;
      if(panel.open) action();
    },seconds*1000);
  }
  function clearVideo() {
    cancelRetry();
    clearTimeout(timer);
    incoming=false;
    reception(null);
    pending=[];
    source=buffer=null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    if(url) URL.revokeObjectURL(url);
    url="";
  }
  function controls(busy,disabled=false) {
    searching=busy;
    menu.disabled=busy || !channels.length || disabled;
    guideOpen.hidden=amateur;
    guideOpen.disabled=menu.disabled || amateur;
    mode.disabled=disabled;
    controlIcon("tvMode",amateur?"freeview":"amateur",amateur?"Freeview":"Amateur TV");
    byId("tvBand").textContent=amateur?"UK Amateur TV":"UK Freeview TV";
    refreshGuide();
    wheel.setAttribute("aria-disabled",menu.disabled);
    wheel.tabIndex=menu.disabled?-1:0;
    renderQuick();
    progress.hidden=!busy;
    scanButton.disabled=disabled;
    scanButton.classList.toggle("scanning",busy);
    controlIcon("tvScan",busy?"stop":"scan",busy?"Stop scan":amateur?"Scan ATV":"Scan TV");
  }
  function fail(message,automatic=false) {
    clearVideo();
    controls(false,tv?.readyState!==WebSocket.OPEN);
    if(automatic && !amateur && !menu.disabled) {
      retryLater("Picture interrupted.",()=>select(menu.selectedIndex));
      return;
    }
    show("TV",message,menu.disabled?"":"Try again");
  }
  function waiting(rows) {
    if(incoming)clearVideo();
    const reserved=!rows.length||rows.some(([,activity])=>/^(Idle|Reserved|Disabled)/.test(activity));
    show("BUSY",reserved?"Waiting for a TV receiver":"All SDRs are in use");
    const size=overlay.clientHeight<260?2:3;
    const pages=Math.max(1,Math.ceil(rows.length/size));
    const page=Math.floor(Date.now()/5000)%pages;
    byId("tvOccupants").replaceChildren(...rows.slice(page*size,(page+1)*size).map(([name,activity])=>{
      const line=document.createElement("div"),title=document.createElement("b"),info=document.createElement("span");
      title.textContent=name; info.textContent=activity;
      line.append(title,info);
      return line;
    }));
  }
  function append() {
    if(!buffer || buffer.updating || !pending.length || source.readyState!=="open") return;
    try {
      if(video.currentTime>45 && buffer.buffered.length && buffer.buffered.start(0)<video.currentTime-40) {
        buffer.remove(0,video.currentTime-20);
      } else buffer.appendBuffer(pending.shift());
    } catch {fail("Playback stopped.",true)}
  }
  function startVideo() {
    const media=source=new MediaSource();
    let priming=true;
    incoming=true;
    media.onsourceopen=()=>{
      if(media!==source) return;
      try {
        const b=buffer=media.addSourceBuffer(codec);
        b.onupdateend=()=>{
          if(b!==buffer) return;
          // Let the first complete audio/video fragments arrive before the
          // playback clock starts. Only auto-start once per channel.
          const ranges=video.buffered;
          if(priming && ranges.length && ranges.end(0)-ranges.start(0)>=1) {
            priming=false;
            video.play().catch(()=>{if(media===source)show("TV","Press play to watch.","Play")});
          }
          append();
        };
        b.onerror=()=>{if(b===buffer)fail("Video interrupted.",true)};
        append();
      } catch {fail("This browser cannot play live TV.")}
    };
    video.src=url=URL.createObjectURL(media);
  }
  const send=(action,index)=>tv.send(JSON.stringify({action,index,serial:++serial}));
  function select(index, delay=0) {
    if(!channels.length || menu.disabled || tv?.readyState!==WebSocket.OPEN) return;
    clearVideo();
    ++serial;
    const i=menu.selectedIndex=((index%channels.length)+channels.length)%channels.length;
    if(amateur) lastAmateur=channels[i];
    else {
      if(wantedSid!==channels[i].sid) attempts=0;
      wantedSid=channels[i].sid;
      try {localStorage.setItem("easy-tv-last",String(wantedSid))} catch {}
    }
    renderChannel();
    show("TUNING","Tuning "+channels[i].name+"…");
    timer=setTimeout(()=>{if(tv?.readyState===WebSocket.OPEN) send(amateur?"datvPlay":"play",i)},delay);
  }
  function display(items,found) {
    channels=items;
    menu.replaceChildren(...items.map((c,i)=>new Option((c.number?c.number+" · ":"")+c.name,i)));
    controls(false);
    if(!items.length) {
      menu.add(new Option("No channels yet",""));
      renderChannel();
      if(amateur) show("ATV",found===0?"No amateur TV channels decoded. Try again when a station is on air.":
        "Use the scan icon at the bottom right to find amateur TV. Your Freeview channels stay saved.");
      else show("TV","Connect a TV aerial, then use the scan icon at the bottom right.");
      return;
    }
    if(amateur) {
      const index=items.findIndex(c=>c.hz===lastAmateur?.hz && c.sid===lastAmateur.sid);
      if(found!=null) {
        menu.selectedIndex=Math.max(0,index);
        renderChannel();
        show("ATV",found?found+" on air · Choose a station or press Play.":"None on air this time. Saved stations kept.", "Play");
      } else select(Math.max(0,index));
      return;
    }
    let last=wantedSid;
    if(!last) try {last=Number(localStorage.getItem("easy-tv-last"))}catch{}
    select(Math.max(0,items.findIndex(c=>c.sid===last)));
  }
  video.onplaying=()=>{if(incoming){attempts=0;show("LIVE","")}};
  video.onwaiting=()=>{if(incoming && !video.paused && video.currentTime>0)byId("tvBadge").textContent="WAITING"};
  video.onerror=()=>{if(incoming && video.error)fail("Video interrupted.",true)};
  video.ontimeupdate=()=>{
    if(video.buffered.length && !video.paused && video.buffered.end(video.buffered.length-1)-video.currentTime>12)
      video.currentTime=video.buffered.end(video.buffered.length-1)-1.5;
  };
  menu.onchange=()=>select(menu.selectedIndex,180);
  menu.addEventListener("wheel",e=>{
    if(e.ctrlKey||e.metaKey||!e.deltaY||menu.disabled) return;
    e.preventDefault();select(menu.selectedIndex+Math.sign(e.deltaY),180);
  },{passive:false});
  function changeMode(value) {
    clearVideo();
    amateur=value;
    channels=[];
    menu.replaceChildren();
    controls(false,true);
    renderChannel();
    show("TV","Loading channels…");
    send(amateur?"datvList":"stop");
  }
  mode.onclick=()=>changeMode(!amateur);
  scanButton.onclick=()=>{
    if(searching) {changeMode(amateur);return}
    clearVideo();
    progress.value=0;
    controls(true);
    show("SCAN",amateur?"Looking for amateur TV…":"Looking for Freeview channels…");
    send(amateur?"datvScan":"scan");
  };
  open.onclick=()=>{
    if(survey) return;
    attempts=0;
    amateur=false;
    wantedSid=null;
    favourites=null;
    panel.showModal();
    window.mobileRadio?.off();
    guideTimer=setInterval(refreshGuide,5000);
    video.volume=volume.valueAsNumber/100;
    video.muted=muted;
    audioControls();
    controls(false,true);
    if(!window.MediaSource?.isTypeSupported(codec)) {
      show("TV","This browser needs support for live H.264 video.");
      return;
    }
    connectTV();
  };
  function connectTV() {
    if(!panel.open || tv) return;
    show("TV",attempts?"Reconnecting to Freeview…":"Connecting to TV receiver…");
    const ws=tv=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+"/freeview");
    let unavailable="";
    ws.binaryType="arraybuffer";
    ws.onmessage=e=>{
      if(tv!==ws) return;
      if(typeof e.data!=="string") {
        if(incoming) {
          if(pending.length>256) {fail("Playback fell behind.",true);return}
          pending.push(e.data);
          append();
        }
        return;
      }
      const m=JSON.parse(e.data);
      if(m.serial!=null && m.serial!==serial) return;
      if(m.guide) {programmes=m.guide;refreshGuide()}
      if(m.favourites || m.favouriteError) {
        if(m.favourites) favourites=m.favourites;
        busy(false);
        if(m.favouriteError) byId("tvQuickError").textContent=m.favouriteError;
        else if(editor.open) editor.close();
        renderQuick();
      }
      if(m.waiting)waiting(m.waiting);
      else if(m.released)fail("Stopped in Advanced settings.");
      else if(m.strength!=null) reception(m.strength);
      else if(m.error) {
        if(m.serial==null) unavailable=m.error;
        else fail(m.error,!searching && !m.error.includes("components are missing"));
      }
      else if(m.amateur) display(m.amateur,m.found);
      else if(m.channels) {
        if(amateur && m.serial==null) changeMode(true);
        else display(m.channels);
      }
      else if(m.step) {
        progress.max=m.total;progress.value=m.step;
        status.textContent=(m.hz?(m.hz/1e6)+" MHz · ":"")+"Scanning "+m.step+" of "+m.total+" · "+m.found+" channels";
      } else if(m.playing!=null) {
        show("TUNING","Starting "+channels[m.playing].name+"…");
        startVideo();
      }
    };
    ws.onclose=()=>{
      if(tv===ws) {
        tv=null;
        editor.close();busy(false);
        clearVideo();controls(false,true);
        retryLater(unavailable?"Receiver in use.":"Connection lost.",connectTV);
      }
    };
  }
  byId("tvBack").onclick=()=>panel.close();
  panel.onclose=()=>{
    if(powered) window.mobileRadio?.play();
    clearInterval(guideTimer);
    guide.close();
    tv?.close();tv=null;
    clearVideo();
  };
})();
