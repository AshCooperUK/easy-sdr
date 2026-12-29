"use strict";
(()=>{
  const el=byId, panel=el("drivePanel"), media=el("backgroundRadio"), ms=navigator.mediaSession;
  const groupSelect=el("driveGroups");
  let shownLibrary=null;
  function showGroups(){
    if(hasOpenSelector&&groupSelect.matches(":open"))return;
    if(shownLibrary!==library){
      groupSelect.replaceChildren(...library.map(g=>new Option(g.name,g.name)));
      shownLibrary=library;
    }
    if(groupSelect.selectedIndex!==bankIndex)groupSelect.selectedIndex=bankIndex;
  }
  groupSelect.onchange=()=>{chooseGroup(groupSelect.value);showGroups()};
  groupSelect.onblur=showGroups;
  const launch=document.createElement("button");
  launch.id="openDrive";
  launch.title="Driving display";
  launch.setAttribute("aria-label",launch.title);
  launch.setAttribute("aria-haspopup","dialog");
  launch.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 11l2-6h12l2 6M4 11h16l2 3v5H2v-5zM6 15h2m8 0h2M5 19v2m14-2v2"/></svg>';
  el("openTV").before(launch);
  const driveKeys=Array.from({length:4},(_,k)=>{
    const button=document.createElement("button");
    button.innerHTML="<small>F"+(k+1)+"</small><span></span>";
    button.onclick=()=>{if(powered && shortcuts[k])recallQuick(k)};
    el("driveQuick").append(button);
    return button;
  });
  function step(delta){
    if(powered&&!survey&&!el("freeview").open&&all.length){stepDrum(delta);refresh()}
  }
  // Keep a single recorder, including its remote status, notices and accessible label.
  const recordButton=el("record"), recordHome=recordButton.parentElement;
  const recordNotice=el("recordNotice"), noticeHome=recordNotice.parentElement;
  function show(){
    if(survey || el("freeview").open)return;
    if(!powered)setPower(true);
    // Share the actual channel menu, including live programme updates and scan handling.
    el("driveStationPicker").append(radioChannels);
    el("driveClose").before(recordButton);
    panel.append(recordNotice);
    panel.showModal();refresh();
  }
  panel.addEventListener("close",()=>{
    if(panel.open)return;
    radioPicker.append(radioChannels);
    recordHome.append(recordButton);
    noticeHome.append(recordNotice);
  });
  launch.onclick=show;
  el("openDriveSettings").onclick=()=>{el("cancelGain").click();show()};
  el("driveClose").onclick=()=>panel.close();
  el("drivePrev").onclick=()=>step(-1);
  el("driveNext").onclick=()=>step(1);
  el("driveScan").onclick=()=>{
    if(bank.name==="UK DAB Radio"&&!scanning&&!onlyFavourites)panel.close();
    el("scan").click();refresh();
  };
  el("driveHold").onclick=()=>{el("hold").click();refresh()};
  el("driveMute").onclick=()=>{if(suspended)resume();else el("mute").click();refresh()};
  el("driveLevel").oninput=event=>{
    volume.value=event.target.value;
    volume.dispatchEvent(new Event("input",{bubbles:true}));
  };
  function refresh(){
    const name=channelName(selected), freq=frequency(selected).replace(/(\.\d*?[1-9])0+ MHz$/,"$1 MHz").replace(/\.0+ MHz$/," MHz");
    if(panel.open){
      el("driveStation").textContent=name;
      el("driveStation").classList.toggle("long",name.length>12);
      el("driveGroup").textContent=bank.name;
      showGroups();
      el("driveMode").textContent=phase;
      el("driveFreq").textContent=freq;
      el("driveScan").textContent=el("scan").textContent;
      el("driveHold").disabled=!scanning;
      el("driveHold").setAttribute("aria-pressed",String(paused));
      el("driveHold").textContent=paused?"Resume":"Hold";
      el("driveMute").setAttribute("aria-pressed",String(muted));
      el("driveMute").textContent=suspended?"Play":muted?"Unmute":"Mute";
      el("driveLevel").value=volume.value;
      el("drivePercent").textContent=volume.value+"%";
      driveKeys.forEach((b,k)=>{
        const q=shortcuts[k];
        b.disabled=!q;
        b.lastChild.textContent=q?q.c.name||"CH "+pad(q.n):"—";
        b.setAttribute("aria-pressed",String(!!q&&q.index===bankIndex&&q.n===selected));
      });
    }
    if(!powered||!ms||!enabled||!audio||el("freeview").open||!el("clipAudio").paused)return;
    const title=scanning&&!locked&&!paused?"Scanning":name;
    const artist=bank.name+(title==="Scanning"?"":" · "+freq);
    if(lastTitle!==title+artist&&window.MediaMetadata){
      lastTitle=title+artist;
      try{ms.metadata=new MediaMetadata({title,artist,album:"Easy SDR",artwork:[{src:"/icon-512.png",sizes:"512x512",type:"image/png"}]})}catch{}
    }
  }

  // One audio path at a time. The media element receives the real, squelched
  // radio output. Keep the direct Web Audio path when media routing fails.
  let enabled=true, dest=null, lastTitle="", suspended=false, offered=null, pending=false;
  try{enabled=localStorage.getItem("easy-sdr-background")!=="off"}catch{}
  function state(value){try{if(ms)ms.playbackState=value}catch{}}
  function route(){
    if(!enabled||!ms||!audio?.createMediaStreamDestination||!("srcObject" in media))return false;
    try{
      try{if(navigator.audioSession)navigator.audioSession.type="playback"}catch{}
      dest=audio.createMediaStreamDestination();
      media.srcObject=dest.stream;
      output.connect(dest);
      return true;
    }catch{dest=null;return false}
  }
  function direct(){
    try{if(navigator.audioSession)navigator.audioSession.type="auto"}catch{}
    if(!dest)return;
    output.disconnect(dest);
    dest.stream.getTracks().forEach(t=>t.stop());
    dest=null;media.srcObject=null;
    output.connect(audio.destination);
  }
  function play(){
    if(!enabled||!powered||!audio||suspended||el("freeview").open||!el("clipAudio").paused)return;
    if(dest&&media.paused&&!pending){
      pending=true;
      const original=dest;
      media.play().then(()=>{if(dest===original&&!media.paused)state("playing")}).catch(e=>{
        if(e.name!=="AbortError"&&dest===original)direct();
      }).finally(()=>{pending=false});
    }
    refresh();
  }
  function off(){
    media.pause();suspended=false;state("none");lastTitle="";
    if(ms)try{ms.metadata=null}catch{}
  }
  function resume(){
    if(!powered||el("freeview").open)return;
    suspended=false;enableAudio();play();
  }
  function pause(){
    suspended=true;media.pause();state("paused");flush();refresh();
  }
  el("mute").addEventListener("click",event=>{
    if(suspended){event.stopImmediatePropagation();resume()}
  },true);
  function actions(active){
    if(!ms)return;
    const handlers={play:resume,pause,previoustrack:()=>step(-1),nexttrack:()=>step(1)};
    for(const [name,fn] of Object.entries(handlers)){
      try{ms.setActionHandler(name,active?fn:null)}catch{}
    }
  }
  media.onplaying=()=>{state("playing");refresh()};
  media.onpause=()=>{if(powered&&dest&&media.paused&&!el("freeview").open&&el("clipAudio").paused)state("paused")};
  el("clipAudio").addEventListener("play",()=>{media.pause();actions(false)});
  el("clipAudio").addEventListener("pause",()=>{actions(enabled);lastTitle="";play()});
  el("freeview").addEventListener("close",()=>{actions(enabled);play()});
  el("openTV").addEventListener("click",()=>actions(false));
  document.addEventListener("visibilitychange",()=>{
    if(!document.hidden&&powered&&audio&&!suspended&&!el("freeview").open)enableAudio();
  });
  window.mobileRadio={route,play,off,refresh,
    edit(){el("bgPlay").value=enabled?"on":"off";el("openDriveSettings").disabled=!!survey},
    save(){
      const next=el("bgPlay").value==="on";
      if(next===enabled)return;
      enabled=next;
      try{localStorage.setItem("easy-sdr-background",next?"on":"off")}catch{}
      actions(next);
      if(!next){off();direct()}
      else if(output){output.disconnect();if(!route())output.connect(audio.destination);play()}
    }
  };
  actions(enabled);

  const install=el("installRadio"),hint=el("installHelp");
  if(window.isSecureContext&&"serviceWorker" in navigator)
    navigator.serviceWorker.register("/worker.js").catch(()=>{hint.textContent="Installation is unavailable in this browser."});
  window.addEventListener("beforeinstallprompt",event=>{event.preventDefault();offered=event;install.hidden=false});
  window.addEventListener("appinstalled",()=>{offered=null;install.hidden=true;hint.textContent="Easy SDR installed."});
  install.hidden=!!navigator.standalone||matchMedia("(display-mode: standalone)").matches;
  install.onclick=async()=>{
    if(offered){const event=offered;offered=null;await event.prompt();return}
    hint.textContent=!window.isSecureContext?"Open Easy SDR over HTTPS to install it.":
      "Use Install app in the browser menu. On iPhone or iPad use Share, then Add to Home Screen.";
  };
})();
