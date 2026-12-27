"use strict";
const byId = id => document.getElementById(id);
const pad = n => String(n).padStart(2, "0");
const frequency = n => (bank.channels[n-1].hz/1e6).toFixed(6)+" MHz";
const channelName=n=>bank.channels[n-1].name || "Channel "+pad(n);
const settingsKey = "easy-sdr-touch-v1";
let saved = {};
try { saved = JSON.parse(localStorage.getItem(settingsKey)) || {}; } catch {}
let library=Library.restore(saved);
let bankIndex=Number.isInteger(saved.bankIndex)&&library[saved.bankIndex]?saved.bankIndex:0;
let bank=library[bankIndex], manual=null;
const populated=g=>g.channels.flatMap((c,i)=>c?[i+1]:[]);
const capacity=g=>g.channels.length>16 ? 40 : 16;
let all=populated(bank), slots=capacity(bank);
let selected=all.includes(bank.selected)?bank.selected:all[0];
let favourites=all.filter(n=>bank.channels[n-1].star);
let shared=!!saved.shared;
let muted = saved.muted === true;
let autoFine=saved.autoFine===true;
let manualGain=Number.isFinite(saved.manualGain) && saved.manualGain>=-20 && saved.manualGain<=80?saved.manualGain:null;
const dabChoices=new Map(Object.entries(saved.dabChoices||{}).filter(([,v])=>Number.isInteger(v)&&v>0&&v<=65535));
const radioPicker=document.createElement("div");
radioPicker.className="channelPicker";
const radioChannels=document.createElement("select");
radioChannels.id="radioChannels";
radioChannels.setAttribute("aria-label","Choose radio channel");
byId("channel").before(radioPicker);
radioPicker.append(byId("channel"),radioChannels);
const dabSelect=document.createElement("select");
dabSelect.id="dabStation";
dabSelect.setAttribute("aria-label","Choose DAB station");
dabSelect.hidden=true;
radioPicker.after(dabSelect);
let dabInfo=null,dabSince=0,dabLast="",dabStarted=false;
function resetDab() {
  dabInfo=null;dabLast="";dabSince=performance.now();dabStarted=false;
  dabSelect.hidden=true;
  radioPicker.hidden=false;
}
function dabStatus(frame,extra) {
  if(frame.byteLength<=extra+4 || new DataView(frame).getUint32(extra)!==0x4441423a) return;
  const data=new TextDecoder().decode(new Uint8Array(frame,extra+4));
  if(data===dabLast) return;
  dabLast=data;
  dabInfo=JSON.parse(data);
  if(bank.channels[selected-1].sid || !dabInfo.stations.length) {
    dabSelect.hidden=true;
    radioPicker.hidden=false;
    return;
  }
  const wanted=dabChoices.get(String(bank.channels[selected-1].hz));
  const current=dabInfo.playing||wanted;
  const options=dabInfo.stations.sort((a,b)=>Library.stationNames.compare(a[1],b[1]))
    .map(([id,name])=>new Option(name,id));
  if(!options.some(opt=>Number(opt.value)===current))
    options.unshift(new Option("Choose station…",""));
  dabSelect.replaceChildren(...options);
  dabSelect.value=String(current||"");
  dabSelect.hidden=false;
  radioPicker.hidden=true;
  dabSelect.title=dabSelect.selectedOptions[0]?.textContent||"Choose station";
}
dabSelect.onchange=()=>{
  const id=Number(dabSelect.value);
  if(!id || bank.channels[selected-1].mode!=="DAB") return;
  enableAudio();
  dabChoices.set(String(bank.channels[selected-1].hz),id);
  buildPlans();
  tune(selected,true);
};
let corrections=new Int16Array(40);
let paused=false, pausedAt=0;
const supportsFine=mode=>["AM","NFM","WFM"].includes(mode);
const volume = byId("volume");
const squelch = byId("squelch");
byId("squelchControl").hidden=false;
byId("openAdvanced").hidden=false;
if(Number.isFinite(saved.squelch)) squelch.value=saved.squelch;
if (Number.isFinite(saved.volume)) volume.value = saved.volume;
function rememberBank() {
  if(manual) return;
  bank.selected=selected;
  bank.favOnly=onlyFavourites;
  bank.channels.forEach((c,i)=>{if(c) c.star=favourites.includes(i+1)});
}
function saveSettings(groups=library,index=bankIndex) {
  rememberBank();
  try {
    localStorage.setItem(settingsKey, JSON.stringify({
      groups,bankIndex:index,shared,scanGroups:tourNames,autoFine,manualGain,dabChoices:Object.fromEntries(dabChoices),
      channel:selected, stars:favourites, muted, volume:volume.valueAsNumber,
      waterfall:!byId("waterfall").hidden, squelch:squelch.valueAsNumber,
      onlyFavourites
    }));
  } catch {
    if(groups!==library) throw new Error("Could not save groups in this browser. Export a backup first.");
  }
}


const badge=document.querySelector("header span");
const radioPanel=badge.closest(".radio");
let powered=true;
try {powered=sessionStorage.getItem("easy-sdr-power")!=="off"} catch {}
function powerKey(id){
  const button=document.createElement("button");
  button.id=id;
  button.className="powerKey";
  button.innerHTML='<svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"><path d="M12 2v10 M6.4 5.7a9 9 0 1 0 11.2 0"/></svg>';
  button.onclick=()=>setPower(!powered);
  return button;
}
const powerButton=powerKey("power");
badge.after(powerButton);
const streamHost=document.currentScript.dataset.stream || location.host;
const recorder=radioRecorder(badge,streamHost);
const help=document.createElement("div");
help.hidden=true;
help.id="connectionHelp";
help.innerHTML='<button type="button">Retry</button> <a href="/check" target="_blank" rel="noopener">Connection test</a> · <a href="/demo" target="_blank" rel="noopener">Demo</a>';
badge.closest("header").after(help);
help.querySelector("button").onclick=()=>{
  if(socket?.readyState===WebSocket.OPEN) tuneWindow(true);
  else if(!socket || socket.readyState===WebSocket.CLOSED) connect();
};
const waterfall=byId("waterfall");
let scanning=false, onlyFavourites=!!(bank.favOnly && favourites.length), phase="HOLD", previousStatus="";
if(onlyFavourites && !favourites.includes(selected)) selected=favourites[0];
let bars,levels,gates,confirmed;
let locked=false, acquiredAt=0, skipChannel=0, skipUntil=0, waitUntil=0, nextStep=0;
let connected=false, socket=null, lastPacket=0, tvPaused=false;
const group=()=>onlyFavourites ? favourites : all;
let plans=[], desired="", tuned="", tour=null, survey=null;
let tourNames=Array.isArray(saved.scanGroups)?saved.scanGroups:[];
let tourPosition=0;
// Receiver packets have 16 or 40 positions. A larger group is split into
// blocks of 40, with each packet mapped back to its original preset numbers.
const blockStart=n=>Math.floor((n-1)/40)*40;
function channelPlans(source,numbers) {
  const result=[];
  const blocks=new Map();
  for(const n of numbers) {
    const base=blockStart(n);
    if(!blocks.has(base)) blocks.set(base,[]);
    blocks.get(base).push({...source.channels[n-1],n});
  }
  for(const [base,channels] of blocks) {
    for(const batch of Search.windows(channels)) {
      const window=Array(capacity(source)).fill(null);
      for(const {n,hz,mode,sid} of batch) window[n-base-1]=mode==="DAB"?[hz,mode,sid||dabChoices.get(String(hz))||0]:autoFine && supportsFine(mode)?[hz,mode,true]:[hz,mode];
      const plan=JSON.stringify(window);
      for(const {n} of batch) result[n]=plan;
    }
  }
  return result;
}
function buildPlans() {
  plans=channelPlans(bank,manual?[selected]:all);
  const size=blockStart(all.at(-1))+slots;
  bars=new Uint8Array(size);
  levels=new Uint8Array(size);
  gates=new Uint8Array(size);
  confirmed=new Uint8Array(size);
}
buildPlans();

function recordingSelection(skip) {
  const windows=[];
  for(const i of scanning && tour?tour:[bankIndex]) {
    const source=i===bankIndex?bank:library[i];
    const numbers=!scanning?[selected]:tour?populated(source):group();
    const layout=i===bankIndex?plans:channelPlans(source,numbers);
    const rows=new Map();
    for(const n of numbers) {
      const c=source.channels[n-1];
      if(c.mode==="RF") continue;
      // Voice channels in one hardware window are monitored simultaneously.
      // Broadcast stations get individual turns even within a shared window.
      const plan=layout[n];
      const key=["NFM","AM"].includes(c.mode)?blockStart(n)+plan:n;
      if(!rows.has(key)) rows.set(key,{group:source.name,plan,numbers:[]});
      rows.get(key).numbers.push(n);
    }
    windows.push(...rows.values());
  }
  if(!windows.length || survey) return null;
  const useCurrent=bank.channels[selected-1].mode!=="RF";
  return {windows,group:useCurrent?bank.name:windows[0].group,
    number:useCurrent?selected:windows[0].numbers[0],scanning,paused,
    tour:!!tour,favourites:onlyFavourites,manual:!!manual,fine:autoFine,
    gain:manualGain??"auto",squelch:squelch.valueAsNumber,
    offset:-new Date().getTimezoneOffset(),skip};
}
function followRecording(state) {
  if(!powered || survey) return;
  const [hz,mode,sid]=state.channel;
  const i=library.findIndex(g=>g.name===state.group);
  const c=library[i]?.channels[state.number-1];
  const direct=state.manual || !c || c.hz!==hz || c.mode!==mode || (c.sid && c.sid!==sid);
  const dest=direct?Math.max(i,0):i;
  const n=direct?library[dest].channels.length+1:state.number;
  const changed=bankIndex!==dest || !!manual!==direct || (direct && (manual?.hz!==hz || manual?.mode!==mode));
  const rebuild=changed || state.fine!==autoFine || (mode==="DAB" && sid && !c?.sid && dabChoices.get(String(hz))!==sid);
  if(mode==="DAB" && sid && !c?.sid) dabChoices.set(String(hz),sid);
  autoFine=state.fine;
  if(changed || n!==selected) flush();
  if(changed) {
    rememberBank();
    bankIndex=dest;
    bank=library[dest];
    manual=direct?{name:"Manual · "+mode,hz,mode,star:false,...(mode==="DAB" && sid?{sid}:{})}:null;
    if(manual) bank={...bank,channels:[...bank.channels,manual]};
    all=populated(bank);
    slots=capacity(bank);
    favourites=all.filter(k=>bank.channels[k-1].star);
    drawKeys();
  }
  selected=n;
  if(rebuild) buildPlans();
  onlyFavourites=state.favourites && favourites.includes(n);
  tour=state.tour?library.flatMap((g,k)=>state.groups.includes(g.name)?[k]:[]):null;
  if(tour) {tourNames=state.groups;tourPosition=all.indexOf(n)}
  scanning=state.scanning;
  paused=state.paused;
  if(!advanced.open) manualGain=state.gain;
  if(squelch.valueAsNumber!==state.squelch) {squelch.value=state.squelch;showSquelch()}
  tuneWindow();
  locked=state.locked;
  refresh();
}
function resumeRadio() {
  if(!powered) return;
  nextStep=performance.now()+260;
  locked=false;
  if(paused) pausedAt=performance.now();
  tuneWindow(true);
  refresh();
}
// The drum moves immediately. Avoid queuing a USB retune and a new DAB
// decoder for every station passed while rolling, swiping or holding a key.
let tuneTimer=0;
function cancelTuneTimer() {
  clearTimeout(tuneTimer);
  tuneTimer=0;
}
function requestTune() {
  tuneTimer=0;
  if(socket?.readyState!==WebSocket.OPEN) return;
  socket.send("tune:"+desired);
}
function tuneWindow(force=false,scrolling=false) {
  const next=survey ? survey.plan : plans[selected];
  if(!force && next===desired && !tuneTimer) return;
  recorder.finish();
  tvPaused=false;
  cancelTuneTimer();
  resetDab();
  desired=next;
  corrections.fill(0);
  tuned="";
  locked=false;
  gates.fill(0);confirmed.fill(0);bars.fill(0);levels.fill(0);
  flush();
  if(socket?.readyState===WebSocket.OPEN) {
    if(scrolling && !survey) tuneTimer=setTimeout(requestTune,200);
    else requestTune();
    help.hidden=true;
    badge.textContent="TUNING";
    byId("caption").textContent="";
    displayMeter();
  }
}

const meter = byId("meter");
for (let k=0;k<11;k++) {
  const bar = document.createElement("i");
  bar.style.height = (4+k*1.25)+"px";
  meter.append(bar);
}
function addKey(parent,n,callback,prefix) {
  const button = document.createElement("button");
  button.textContent=pad(n);
  button.dataset.channel=n;
  const c=bank.channels[n-1];
  button.title=channelName(n)+" · "+frequency(n)+" · "+c.mode;
  button.setAttribute("aria-label",prefix+" channel "+pad(n)+(c.name?" "+c.name:""));
  if(c.name && parent!==undefined && parent.classList.contains("keys")) {
    const detail=document.createElement("small");
    detail.textContent=c.name;
    button.append(detail);
    button.classList.add("named");
  }
  button.onclick=()=>callback(n);
  parent.append(button);
  return button;
}
// The drum lists populated preset numbers, including gaps in the numbering.
const keyPanel=byId("presets");
keyPanel.classList.remove("keys");
keyPanel.innerHTML=`
  <div id="drum" role="slider" aria-label="Channel" aria-orientation="vertical" tabindex="0">
    <div class="slot"></div><div class="slot current"></div><div class="slot"></div>
  </div>`;
const drum=byId("drum");
const quick=document.createElement("div");
quick.id="quick";
quick.setAttribute("role","group");
quick.setAttribute("aria-label","Quick favourites");
keyPanel.after(quick);
const quickDialog=byId("quickDialog"),tuneDialog=byId("tuneDialog");
const quickSlot=byId("quickSlot"),quickGroup=byId("quickGroup"),quickChannel=byId("quickChannel");
let quickRevision=0;
let shortcuts=[];
// A hold edits this key without also recalling its station on release.
function bindQuickButton(button,k,edit=editQuick,recall=recallQuick,available=()=>!editing()) {
  let press=null, blocked=false;
  function cancel() {
    if(!press) return;
    clearTimeout(press.timer);
    press=null;
    blocked=true;
  }
  function begin(key,x,y) {
    cancel();
    blocked=false;
    press={key,x,y,timer:setTimeout(()=>{
      cancel();
      if(button.isConnected && !button.disabled && available()) edit(k);
    },600)};
  }
  button.onpointerdown=e=>{
    if(!e.isPrimary || e.button!==0) return;
    button.setPointerCapture(e.pointerId);
    begin(e.pointerId,e.clientX,e.clientY);
  };
  button.onpointermove=e=>{
    if(press?.key===e.pointerId && Math.hypot(e.clientX-press.x,e.clientY-press.y)>12) cancel();
  };
  button.onpointerup=e=>{
    if(press?.key!==e.pointerId) return;
    clearTimeout(press.timer);
    press=null;
  };
  button.onpointercancel=button.onlostpointercapture=button.onblur=cancel;
  button.oncontextmenu=e=>e.preventDefault();
  button.onkeydown=e=>{
    if(e.key!==" " && e.key!=="Enter") return;
    e.preventDefault();
    if(!e.repeat) begin(e.key);
  };
  button.onkeyup=e=>{
    if(press?.key!==e.key) return;
    e.preventDefault();
    clearTimeout(press.timer);
    press=null;
    button.click();
  };
  button.onclick=e=>{
    if(blocked && e.detail!==0) {e.preventDefault();return}
    if(!button.disabled && available()) recall(k);
  };
}
function recallQuick(k) {
  const link=shortcuts[k];
  if(link) activate(link.index,link.n);
  else editQuick(k);
}
function showShortcuts() {
  shortcuts=Array(4).fill(null);
  library.forEach((g,i)=>g.channels.forEach((c,j)=>{
    for(const slot of c?.quick||[]) shortcuts[slot-1]={index:i,n:j+1,c,g};
  }));
  shortcuts.forEach((link,k)=>{
    let b=quick.children[k];
    if(!b) {
      b=document.createElement("button");
      b.innerHTML="<span></span><small></small>";
      b.dataset.key=k+1;
      bindQuickButton(b,k);
      quick.append(b);
    }
    b.removeAttribute("aria-pressed");
    b.firstChild.textContent=link?link.c.name||"CH "+pad(link.n):"+ F"+(k+1);
    b.lastChild.textContent=link?(link.c.name?pad(link.n)+" · ":"")+link.g.name:"Assign";
    b.classList.toggle("empty",!link);
    b.title=link?"F"+(k+1)+" · "+link.g.name+" · "+pad(link.n)+" · "+(link.c.hz/1e6).toFixed(6)+" MHz":"Assign F"+(k+1);
    b.setAttribute("aria-label",link?b.title+" "+link.c.name:b.title);
    b.title+=" · Hold to edit";
    b.setAttribute("aria-description","Hold to edit this quick favourite");
  });
}
function chooseQuickChannel(n) {
  const g=library[+quickGroup.value];
  quickChannel.replaceChildren(...populated(g).map(num=>{
    const c=g.channels[num-1];
    return new Option(pad(num)+(c.name?" · "+c.name:"")+" · "+(c.hz/1e6).toFixed(6)+" MHz",num);
  }));
  if(g.channels[n-1]) quickChannel.value=n;
}
function showQuickSlot() {
  const link=shortcuts[+quickSlot.value-1];
  quickGroup.value=link?.index??bankIndex;
  chooseQuickChannel(link?.n??(manual?library[bankIndex].selected:selected));
  byId("clearQuick").disabled=!link;
}
function editQuick(k) {
  quickRevision=revision;
  byId("quickError").textContent="";
  quickSlot.replaceChildren(...shortcuts.map((link,i)=>new Option("F"+(i+1)+" · "+(link?link.c.name||link.g.name+" "+pad(link.n):"Unassigned"),i+1)));
  quickSlot.value=k+1;
  quickGroup.replaceChildren(...library.map((g,i)=>new Option(g.name,i)));
  showQuickSlot();
  quickDialog.showModal();
}
quickSlot.onchange=showQuickSlot;
quickGroup.onchange=()=>chooseQuickChannel(library[+quickGroup.value].selected);
byId("cancelQuick").onclick=()=>quickDialog.close();
async function storeQuick(clear) {
  const slot=+quickSlot.value;
  const updated=structuredClone(library);
  for(const g of updated) for(const c of g.channels) if(c?.quick) {
    c.quick=c.quick.filter(k=>k!==slot);
    if(!c.quick.length) delete c.quick;
  }
  if(!clear) {
    const target=updated[+quickGroup.value].channels[+quickChannel.value-1];
    (target.quick??=[]).push(slot);
  }
  for(const el of byId("quickForm").elements) el.disabled=true;
  try {
    await publishLibrary(updated,quickRevision);
    // Apply just the shortcut metadata, preserving current listening position.
    library.forEach((g,i)=>g.channels.forEach((c,j)=>{
      if(!c) return;
      const links=updated[i].channels[j].quick;
      if(links) c.quick=links; else delete c.quick;
    }));
    showShortcuts();
    refresh();
    saveSettings();
    quickDialog.close();
  } catch(error) {byId("quickError").textContent=error.message}
  finally {
    for(const el of byId("quickForm").elements) el.disabled=false;
    byId("clearQuick").disabled=!shortcuts[slot-1];
  }
}
byId("quickForm").onsubmit=e=>{e.preventDefault();storeQuick(false)};
byId("clearQuick").onclick=()=>storeQuick(true);
quickDialog.oncancel=e=>{if(pending) e.preventDefault()};
function activate(index,n) {
  tour=null;
  if(!manual && index===bankIndex) {tune(n);return}
  rememberBank();
  library[index].selected=n;
  library[index].favOnly=false;
  replaceLibrary(library,index);
}
function renderDrum() {
  const numbers=all;
  const pos=numbers.indexOf(selected);
  const manualNow=!!manual && selected===bank.channels.length;
  drum.setAttribute("aria-valuemin","1");
  drum.setAttribute("aria-valuemax",numbers.length);
  drum.setAttribute("aria-valuenow",pos+1);
  drum.setAttribute("aria-valuetext",(manualNow?"":pad(selected)+" ")+channelName(selected)+" "+frequency(selected));
  const key=selected+":"+numbers.length;
  if(drum.dataset.view!==key) {
    drum.dataset.view=key;
    [...drum.children].forEach((row,i)=>{
      const n=numbers.length===1&&i!==1?null:numbers[(pos+i-1+numbers.length)%numbers.length];
      row.replaceChildren();
      if(!n) return;
      row.innerHTML="<strong></strong><span></span><small></small>";
      row.firstChild.textContent=manualNow&&i===1?"—":pad(n);
      row.children[1].textContent=channelName(n);
      row.lastChild.textContent=frequency(n).split(" ")[0].replace(/0+$/,"").replace(/\.$/,".0");
      row.lastChild.append(Object.assign(document.createElement("em"),{textContent:" MHz"}));
      row.title=channelName(n)+" · "+frequency(n);
    });
  }
  shortcuts.forEach((link,i)=>{
    if(link) quick.children[i].setAttribute("aria-pressed",String(link.index===bankIndex && link.n===selected));
  });
}
function stepDrum(delta) {
  const numbers=all;
  const i=numbers.indexOf(selected);
  const n=numbers[((i+delta)%numbers.length+numbers.length)%numbers.length];
  if(manual && n!==selected) activate(bankIndex,n);
  else tune(n,delta===0,delta!==0);
}

// Option values are the actual preset numbers, even for sparse groups or
// stations that share a DAB frequency. The heading remains the short name.
let radioTitles=new Map(),menuGroup=null,guideDue=0;
const hasOpenSelector=CSS.supports("selector(:open)");
const pickerOpen=()=>hasOpenSelector && radioChannels.matches(":open");
function radioLabel(n) {
  const c=bank.channels[n-1];
  const mhz=(c.hz/1e6).toFixed(6).replace(/0+$/,"").replace(/\.$/,".0")+" MHz";
  if(manual && n===bank.channels.length) return "Manual · "+mhz;
  const programme=c.mode==="DAB" || (c.mode==="WFM" && c.hz>=87500000 && c.hz<=108000000)
    ?radioTitles.get(c.name):null;
  const name=channelName(n);
  if(name==="Channel "+pad(n)) return name+" · "+mhz;
  const label=pad(n)+" · "+name;
  if(programme && programme!==name) return label+" – "+programme;
  if(name===mhz || (c.mode==="WFM" && name===mhz.replace(" MHz"," FM"))) return label;
  return label+" – "+mhz;
}
function drawRadioMenu() {
  if(pickerOpen()) return;
  menuGroup=bank;
  radioChannels.replaceChildren(...all.map(n=>new Option(radioLabel(n),n)));
  radioChannels.value=String(selected);
}
async function refreshRadioTitles() {
  if(!powered || Date.now()<guideDue || !bank.channels.some(c=>c?.mode==="WFM" || c?.mode==="DAB")) return;
  guideDue=Date.now()+30000;
  try {
    const response=await fetch("/radio-now");
    if(!response.ok) return;
    radioTitles=new Map(Object.entries(await response.json()));
    if(menuGroup===bank && !pickerOpen()) all.forEach((n,i)=>{
      const label=radioLabel(n);
      if(radioChannels.options[i].text!==label) radioChannels.options[i].text=label;
    });
  } catch {} // A guide outage must never prevent tuning.
}
setInterval(refreshRadioTitles,5000);
radioChannels.onchange=()=>{
  const n=Number(radioChannels.value);
  if(!powered || !menuGroup?.channels[n-1]) return;
  enableAudio();
  if(menuGroup===bank) tune(n);
  else {
    // A remote scan can enter another group while the list is open.
    const index=library.findIndex(g=>g.name===menuGroup.name);
    if(library[index]?.channels[n-1]) activate(index,n);
  }
};
radioChannels.addEventListener("wheel",e=>{
  if(!powered || pickerOpen() || e.ctrlKey || e.metaKey || !e.deltaY) return;
  e.preventDefault();
  enableAudio();
  stepDrum(Math.sign(e.deltaY));
},{passive:false});
// Radio and TV use identical wheel, keyboard, tap and swipe gestures.
function bindDrum(drum,position,step,activateAudio=()=>{}) {
  drum.onkeydown=e=>{
    const {index,count}=position();
    const delta={ArrowUp:-1,ArrowDown:1,PageUp:-10,PageDown:10,Home:-index,End:count-1-index}[e.key];
    if(delta==null) return;
    e.preventDefault();
    step(delta);
  };
  drum.addEventListener("wheel",e=>{
    if(!e.deltaY || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    activateAudio();
    step(Math.sign(e.deltaY));
  },{passive:false});
  let gesture=null;
  drum.onpointerdown=e=>{
    if(e.button!==0 || !e.isPrimary) return;
    drum.setPointerCapture(e.pointerId);
    gesture={start:e.clientY,steps:0,moved:false};
  };
  drum.onpointermove=e=>{
    if(!gesture || !drum.hasPointerCapture(e.pointerId)) return;
    const dy=gesture.start-e.clientY;
    if(Math.abs(dy)>7) gesture.moved=true;
    const steps=Math.round(dy/drum.firstElementChild.offsetHeight);
    if(steps!==gesture.steps) {
      step(steps-gesture.steps);
      gesture.steps=steps;
    }
  };
  drum.onpointerup=e=>{
    if(!gesture || !e.isPrimary) return;
    activateAudio();
    if(!gesture.moved) {
      const rect=drum.children[1].getBoundingClientRect();
      step(e.clientY<rect.top?-1:e.clientY>rect.bottom?1:0);
    }
    gesture=null;
  };
  drum.onlostpointercapture=()=>gesture=null;
  return ()=>!!gesture;
}
const movingDrum=bindDrum(drum,()=>({index:all.indexOf(selected),count:all.length}),stepDrum,enableAudio);
function drawKeys() {
  drawRadioMenu();
  refreshRadioTitles();
  keyPanel.setAttribute("aria-label",bank.name+" channels");
  delete drum.dataset.view;
  showShortcuts();
}
drawKeys();
// A typed frequency prefers the current group's preset, then other groups.
// An unmatched frequency exists only in the receiver view, never in storage.
const readout=byId("frequency"),directMHz=byId("directMHz");
const copyStatus=document.createElement("span");
copyStatus.id="copyStatus";
copyStatus.setAttribute("role","status");
readout.after(copyStatus);
readout.setAttribute("role","button");
readout.setAttribute("aria-haspopup","dialog");
readout.tabIndex=0;
readout.title="Click to tune · Double-click to copy MHz as a number";
let editTimer=0,statusTimer=0,clickedMHz="",lastTap=0;
let tuneRevision=0;
const directFields=byId("directFields"),directGroup=byId("directGroup");
const directSlot=byId("directSlot"),directNew=byId("directNew");
const directMode=byId("directMode"),tuneForm=byId("tuneForm");
const saveManual=document.createElement("button");
saveManual.id="saveManual";
saveManual.textContent="Save preset";
saveManual.hidden=true;
saveManual.setAttribute("aria-haspopup","dialog");
readout.after(saveManual);
const fineButton=document.createElement("button");
fineButton.id="fineTune";
fineButton.innerHTML="Auto fine-tune<span></span>";
fineButton.title="Correct small AM and FM tuning errors without changing the preset";
readout.after(fineButton);
function showCorrection() {
  const c=bank.channels[selected-1];
  const offset=corrections[selected-blockStart(selected)-1];
  fineButton.hidden=!supportsFine(c.mode);
  fineButton.setAttribute("aria-pressed",String(autoFine && !fineButton.hidden));
  const text=autoFine?" "+(offset>0?"+":"")+offset+" Hz":"";
  if(fineButton.firstElementChild.textContent!==text) fineButton.firstElementChild.textContent=text;
}
fineButton.onclick=()=>{
  autoFine=!autoFine;
  buildPlans();
  tuneWindow();
  recorder.update();
  refresh();
  saveSettings();
};
saveManual.onclick=()=>showTuning((manual.hz/1e6).toFixed(6),true);
function updateDirectGroup() {
  const g=library[Number(directGroup.value)];
  byId("directNewLabel").hidden=!!g;
  directNew.required=!g;
  directSlot.value=g?Library.nextFree(g)+1:1;
  byId("tuneError").textContent="";
}
directGroup.onchange=updateDirectGroup;
function savingPreset(save) {
  directFields.hidden=!save;
  directSlot.required=save;
  directSlot.disabled=!save;
  directNew.required=save && !library[Number(directGroup.value)];
  byId("tuneTitle").textContent=save?"Save as preset":"Tune frequency";
  byId("submitTune").textContent=save?"Save & tune":"Tune";
  byId("saveAsPreset").textContent=save?"Back":"Save as preset";
  byId("tuneError").textContent="";
}
byId("saveAsPreset").onclick=()=>{
  if(directFields.hidden) {
    try {Library.frequency(directMHz.value)}
    catch(error) {byId("tuneError").textContent=error.message;directMHz.focus();return}
  }
  savingPreset(directFields.hidden);
  (directFields.hidden?directMHz:directGroup).focus();
};
function showTuning(value,save=false) {
  clearTimeout(editTimer);
  editTimer=0;
  tuneRevision=revision;
  tuneForm.reset();
  directMHz.value=value;
  directMode.value=save?manual.mode:"";
  directGroup.replaceChildren(...library.map((g,i)=>new Option(g.name,i)),new Option("+ New group",library.length));
  directGroup.value=bankIndex;
  updateDirectGroup();
  savingPreset(save);
  tuneDialog.showModal();
  if(save) directGroup.focus();
  else directMHz.select();
}
async function copyNumber(value) {
  clearTimeout(editTimer);
  editTimer=0;
  clearTimeout(statusTimer);
  try {
    await navigator.clipboard.writeText(value);
    copyStatus.textContent="Copied";
  } catch {
    const field=document.createElement("textarea");
    field.value=value;
    field.style.cssText="position:fixed;opacity:0;top:0;left:0";
    document.body.append(field);
    field.select();
    try {copyStatus.textContent=document.execCommand("copy")?"Copied":"Copy unavailable"}
    catch {copyStatus.textContent="Copy unavailable"}
    field.remove();
    readout.focus();
  }
  statusTimer=setTimeout(()=>copyStatus.textContent="",1600);
}
readout.onclick=e=>{
  const t=performance.now();
  if(e.detail===2 || (editTimer && t-lastTap<380)) {
    lastTap=0;
    copyNumber(clickedMHz);
    return;
  }
  clickedMHz=readout.textContent.split(" ")[0];
  lastTap=t;
  clearTimeout(editTimer);
  editTimer=setTimeout(()=>showTuning(clickedMHz),380);
};
readout.ondblclick=e=>{e.preventDefault();if(editTimer) copyNumber(clickedMHz)};
readout.onkeydown=e=>{
  if(e.key==="Enter" || e.key===" ") {e.preventDefault();showTuning(readout.textContent.split(" ")[0])}
  if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==="c") {e.preventDefault();copyNumber(readout.textContent.split(" ")[0])}
};
byId("cancelTune").onclick=()=>tuneDialog.close();
tuneForm.oninput=()=>byId("tuneError").textContent="";
tuneDialog.oncancel=e=>{if(byId("submitTune").disabled) e.preventDefault()};
tuneForm.onsubmit=async e=>{
  e.preventDefault();
  const submit=byId("submitTune");
  if(submit.disabled) return;
  try {
    const hz=Library.frequency(directMHz.value);
    const requested=directMode.value;
    const order=[bankIndex,...library.map((_,i)=>i).filter(i=>i!==bankIndex)];
    let match=null;
    for(const index of order) {
      const i=library[index].channels.findIndex(c=>c?.hz===hz && (!requested || c.mode===requested));
      if(i>=0) {match={index,n:i+1,mode:library[index].channels[i].mode};break}
    }
    const mode=requested || (manual?.hz===hz?manual.mode:match?.mode) ||
      (hz>=87500000 && hz<108000000?"WFM":hz>=118000000 && hz<137000000?"AM":"NFM");
    if(!directFields.hidden) {
      const index=Number(directGroup.value);
      const name=byId("directName").value.trim();
      rememberBank();
      const groups=Library.addDirect(library,index,directNew.value,directSlot.valueAsNumber-1,{hz,mode,name});
      for(const field of tuneForm.elements) field.disabled=true;
      try {
        await publishLibrary(groups,tuneRevision);
        tour=null;
        replaceLibrary(groups,index);
      } finally {
        for(const field of tuneForm.elements) field.disabled=false;
      }
    } else if(match) {
      activate(match.index,match.n);
    } else {
      tour=null;
      rememberBank();
      replaceLibrary(library,bankIndex,false,{name:"Manual · "+mode,hz,mode,star:false});
    }
    tuneDialog.close();
  } catch(error) {byId("tuneError").textContent=error.message}
};
function updatePanel() {
  byId("channel").textContent=channelName(selected);
  byId("channel").title=channelName(selected);
  if(!pickerOpen()) {
    if(menuGroup!==bank) drawRadioMenu();
    else if(radioChannels.value!==String(selected)) radioChannels.value=String(selected);
  }
  byId("frequency").textContent=frequency(selected);
  saveManual.hidden=!manual;
  showCorrection();
  byId("hold").setAttribute("aria-pressed",String(paused));
  byId("hold").disabled=!scanning;
  byId("hold").title=paused?"Resume scanning":"Pause scanning on this channel";
  byId("bank").textContent=bank.name+(tour ? " · "+(tour.indexOf(bankIndex)+1)+"/"+tour.length : onlyFavourites ? " · FAV" : "");
  byId("mode").textContent=phase;
  byId("scan").textContent=scanning ? "Stop scan" : onlyFavourites ? "Scan favourites" : bank.name==="UK DAB Radio" ? "Scan DAB" : "Scan all";
  renderDrum();
  syncTrace();
  const status = phase==="SCANNING" ? phase : phase+" · "+channelName(selected);
  if (status!==previousStatus) {
    byId("announcement").textContent=status;
    previousStatus=status;
  }
}

// Keep the audio clock running independently of waterfall drawing and UI work.
let audio, output, player, loading=false, audioFailed=false;
function enableAudio() {
  if(!powered) return;
  if (!audio) {
    audio=new AudioContext();
    output=audio.createGain();
    output.gain.value=muted ? 0 : volume.valueAsNumber/100;
    output.connect(audio.destination);
  }
  if(audio.state==="suspended") audio.resume();
  if(!player && !loading) {
    loading=true;
    audio.audioWorklet.addModule("/player.js").then(()=>{
      player=new AudioWorkletNode(audio,"radio-player",{
        numberOfInputs:0,numberOfOutputs:1,outputChannelCount:[1]
      });
      player.connect(output);
      audioFailed=false;
    }).catch(()=>{audioFailed=true}).finally(()=>{loading=false});
  }
}
document.addEventListener("click",enableAudio);
document.addEventListener("keydown",enableAudio);
volume.addEventListener("input",enableAudio);
function flush() {
  player?.port.postMessage("flush");
}
function selectedPCM(frame) {
  let offset=slots*42;
  // PCM is packed by the receiver's raw flags, before local squelch.
  const raw=new Uint8Array(frame,slots,slots);
  const index=selected-blockStart(selected)-1;
  if(!raw[index]) return null;
  for(let i=0;i<index;i++) offset+=raw[i]*1600;
  return new Int16Array(frame,offset,800);
}

function displayMeter() {
  const strength=connected ? bars[selected-1] : 0;
  meter.setAttribute("aria-valuenow",strength);
  Array.from(meter.children).forEach((bar,i)=>bar.classList.toggle("on",i<strength));
}
function refresh() {
  phase=!powered?"OFF":!connected ? (badge.textContent==="TUNING"?"TUNING":"OFFLINE") : paused ? "PAUSED" : !scanning ? "HOLD" :
    locked ? (gates[selected-1] ? "RECEIVING" : "WAITING") : "SCANNING";
  updatePanel();
  displayMeter();
}
function tune(n,keepGroup=false,scrolling=false) {
  if(manual && n!==selected) {activate(bankIndex,n);return}
  tour=null;
  if(n!==selected) flush();
  scanning=paused=locked=false; skipChannel=0;
  if(!keepGroup) onlyFavourites=false;
  selected=n;
  tuneWindow(!connected,scrolling);
  recorder.update();
  refresh();
  saveSettings();
}
function start(skip=false) {
  const excluded=skip?[bank.name,selected]:null;
  paused=false;
  if(manual) activate(bankIndex,library[bankIndex].selected);
  if(tour && skip) {
    advanceTour(performance.now(),true);
    recorder.update(excluded);
    return;
  }
  scanning=true; locked=false;
  const list=group();
  skipChannel=skip && list.length>1 ? selected : 0;
  skipUntil=performance.now()+4000;
  if(skip || !list.includes(selected)) {
    flush();
    selected=list[(list.indexOf(selected)+1)%list.length];
  }
  nextStep=performance.now()+260;
  tuneWindow(!connected);
  recorder.update(excluded);
  refresh();
}
const groupScanButton=document.createElement("button");
groupScanButton.id="scanGroups";
groupScanButton.textContent="Scan groups";
groupScanButton.setAttribute("aria-haspopup","dialog");
groupScanButton.setAttribute("aria-controls","finder");
const findButton=document.createElement("button");
findButton.id="findLocal";
findButton.textContent="Find local";
findButton.setAttribute("aria-haspopup","dialog");
findButton.setAttribute("aria-controls","finder");
findButton.onclick=()=>manage(null,true);
byId("scan").after(groupScanButton,findButton);
groupScanButton.onclick=()=>{
  Search.open(false,library,bankIndex,names=>{
    if(deferred) throw new Error("Presets changed. Go back and reopen Scan groups.");
    beginTour(names);
  });
};
function beginTour(names) {
  tourNames=names;
  tour=library.flatMap((g,i)=>names.includes(g.name)?[i]:[]);
  visitGroup(tour[0]);
  saveSettings();
}
function visitGroup(index) {
  tourPosition=0;
  rememberBank();
  const dest=library[index];
  dest.favOnly=false;
  dest.selected=populated(dest)[0];
  onlyFavourites=false;
  selected=dest.selected;
  locked=false;
  skipChannel=0;
  replaceLibrary(library,index);
  start();
}
// A receiver window may contain a whole bank. Keep the preset position
// separate from the displayed channel so an early call can't skip a range.
function advanceTour(t,skip=false) {
  const interrupted=selected!==all[tourPosition];
  if(skip) {
    skipChannel=selected;
    skipUntil=t+4000;
  }
  if(locked || skip || openSquelch()) flush();
  locked=false;
  if(!interrupted) tourPosition++;
  if(tourPosition>=all.length) {
    tourPosition=0;
    if(tour.length>1) {
      visitGroup(tour[(tour.indexOf(bankIndex)+1)%tour.length]);
      return;
    }
  }
  selected=all[tourPosition];
  nextStep=t+260;
  tuneWindow(!connected);
  refresh();
}
// Single-group broadcast scanning keeps its existing receiver-window order.
function advanceBroadcast(t) {
  const list=group();
  const windows=[...new Set(list.map(n=>plans[n]))];
  const current=windows.indexOf(plans[selected]);
  locked=false;
  flush();
  if(windows.length===1) {
    skipChannel=selected;
    skipUntil=t+4000;
    selected=list[(list.indexOf(selected)+1)%list.length];
  } else {
    const next=windows[(current+1)%windows.length];
    selected=list.find(n=>plans[n]===next);
  }
  nextStep=t+260;
  tuneWindow(!connected);
  refresh();
}
function scan(t) {
  const list=group();
  const index=list.indexOf(selected);
  if(locked) {
    const mode=bank.channels[selected-1].mode;
    if(["WFM","DAB","RF"].includes(mode) && t-acquiredAt>=(mode==="DAB"?10000:mode==="WFM"?6000:1400)) {
      if(tour) advanceTour(t); else advanceBroadcast(t);
      return;
    }
    if(gates[selected-1]) waitUntil=t+(recorder.armed?3100:1800);
    else if(t>=waitUntil) {
      if(tour) {advanceTour(t);return}
      locked=false;nextStep=0;
    }
    // A weak edge can open one block before the carrier. Allow a brief
    // correction at onset only. Never chase peaks during a conversation.
    if(locked && t-acquiredAt>=128) return;
  }
  let best=0, score=-1;
  for(let step=0;step<list.length;step++) {
    const n=list[(index+step)%list.length];
    if(plans[n]!==desired || !confirmed[n-1] || (n===skipChannel && t<skipUntil)) continue;
    // Voice calls can interrupt the sweep. Continuous broadcast carriers
    // must wait for their own preset or the strongest would win every turn.
    if(tour && n!==selected && ["WFM","DAB","RF"].includes(bank.channels[n-1].mode)) continue;
    const strength=levels[n-1];
    if(strength>score) { best=n; score=strength; }
  }
  if(locked) {
    const current=levels[selected-1];
    if(!best || best===selected || (gates[selected-1] && score<current+12)) return;
    flush();
  }
  if(best) {
    // The same channel drives audio, drum, readout and waterfall.
    selected=best;
    if(!locked) acquiredAt=t;
    locked=true;
    waitUntil=t+(recorder.armed?3100:1800);
    return;
  }
  if(t>=nextStep) {
    if(tour) {advanceTour(t);return}
    selected=list[(index+1)%list.length];
    nextStep=t+260;
  }
}
byId("scan").onclick=()=>{
  if(scanning) tune(selected,true);
  else if(bank.name==="UK DAB Radio" && !onlyFavourites) {
    manage(null,true);
    byId("runSearch").click();
  } else start();
};
byId("hold").onclick=()=>{
  if(!scanning) return;
  const now=performance.now();
  if(paused) {
    const elapsed=now-pausedAt;
    nextStep=now+260;
    if(locked) {acquiredAt+=elapsed;waitUntil+=elapsed}
    if(skipUntil>pausedAt) skipUntil+=elapsed;
    paused=false;
  } else {
    paused=true;
    pausedAt=now;
  }
  recorder.update();
  refresh();
};
byId("skip").onclick=()=>start(true);
function updateVolume() {
  byId("level").textContent=volume.value+"%";
  byId("mute").textContent=muted ? "Unmute" : "Mute";
  byId("mute").setAttribute("aria-pressed",String(muted));
  if(output) output.gain.setTargetAtTime(muted ? 0 : volume.valueAsNumber/100,audio.currentTime,.009);
  if(muted || !volume.valueAsNumber) flush();
  saveSettings();
}
volume.oninput=()=>{muted=false;updateVolume()};
byId("mute").onclick=()=>{muted=!muted;updateVolume()};

// Handle the wheel only over a slider; normal page scrolling is unchanged.
document.addEventListener("wheel",event=>{
  const slider=event.target;
  if(!slider.matches('input[type="range"]:enabled') || !event.deltaY || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  const before=slider.value;
  if(event.deltaY<0) slider.stepUp(); else slider.stepDown();
  if(before!==slider.value) {
    slider.dispatchEvent(new Event("input",{bubbles:true}));
    slider.dispatchEvent(new Event("change",{bubbles:true}));
  }
},{passive:false});

const openSquelch=()=>squelch.value===squelch.min;
let requestedMonitor=null;
function requestAudio() {
  const monitor=openSquelch();
  if(socket?.readyState===WebSocket.OPEN && monitor!==requestedMonitor) {
    socket.send(monitor ? "monitor" : "squelch");
    requestedMonitor=monitor;
  }
}
function showSquelch() {
  byId("threshold").textContent=openSquelch() ? "Open" : squelch.value+" dB";
  squelch.setAttribute("aria-valuetext",openSquelch() ? "Open, hear background noise" :
    squelch.value+" decibels above background noise");
  requestAudio();
}
squelch.oninput=()=>{
  enableAudio();
  showSquelch();
  gates.fill(0);
  confirmed.fill(0);
  if(locked && levels[selected-1]<2*squelch.valueAsNumber) locked=false;
  recorder.update();
  saveSettings();
};
showSquelch();

// Compare all inputs before limiting the scan to favourites. A nearby
// transmitter can lift adjacent channels and create additional weak peaks.
// Levels are half-dB units relative to the measured noise floor.
function detect(frame) {
  const raw=new Uint8Array(frame,slots,slots);
  const count=raw.reduce((total,on)=>total+on,0);
  const end=slots*42+1600*count;
  const base=blockStart(selected);
  const strengths=frame.byteLength>=end+slots ? new Uint8Array(frame,end,slots) : bars.subarray(base,base+slots).map(b=>b*6);
  levels.set(strengths,base);
  const extra=end+slots;
  if(autoFine && frame.byteLength>=extra+4+slots*2 &&
     new DataView(frame).getUint32(extra)===0x4146433a) { // AFC: after the strength bytes
    const i=selected-base-1;
    const before=corrections[i];
    corrections.set(new Int16Array(frame,extra+4,slots));
    if(before!==corrections[i]) {showCorrection();syncTrace()}
  }
  if(bank.channels[selected-1].mode==="DAB") dabStatus(frame,extra);
  const peak=Math.max(...strengths);
  const threshold=2*Math.max(6,squelch.valueAsNumber);
  const strongCount=strengths.reduce((n,x)=>n+(x>=12),0);
  for(let i=base;i<base+slots;i++) {
    let adjacent=0;
    if(raw[i-base]) for(let j=base;j<base+slots;j++) {
      if(i!==j && bank.channels[j] && Math.abs(bank.channels[j].hz-bank.channels[i].hz)<=15000)
        adjacent=Math.max(adjacent,levels[j]);
    }
    const spill=adjacent>=levels[i]+24 && adjacent>=40;
    const overload=(peak>=90 || (peak>=60 && strongCount>=3)) && peak>=levels[i]+36;
    const detectByLevel=["DAB","RF"].includes(bank.channels[i]?.mode);
    const open=(raw[i-base] || detectByLevel) && !spill && !overload &&
      levels[i]>=threshold-(gates[i]?5:0);
    // Two consecutive blocks reject the short spike at push-to-talk onset.
    confirmed[i]=open && gates[i] ? 1 : 0;
    gates[i]=open ? 1 : 0;
  }
}

const editor=byId("editor");
let draft;
let editRevision=0;
const favAlert=document.createElement("p");
favAlert.setAttribute("role","alert");
editor.append(favAlert);
let choices=[];
function drawChoices() {
  byId("choices").replaceChildren();
  choices=all.map(n=>addKey(byId("choices"),n,number=>{
  if(draft.has(number)) draft.delete(number); else draft.add(number);
  showChoices();
  },"Favourite"));
}
function showChoices() {
  choices.forEach(b=>b.setAttribute("aria-pressed",String(draft.has(+b.dataset.channel))));
  byId("scanFav").disabled=!draft.size;
}
byId("favourites").onclick=()=>{
  if(manual) activate(bankIndex,library[bankIndex].selected);
  editRevision=revision;
  favAlert.textContent="";
  drawChoices();
  draft=new Set(favourites);
  showChoices();
  editor.showModal();
};
byId("cancel").onclick=()=>editor.close();
async function applyFavourites(scan) {
  const stars=all.filter(n=>draft.has(n));
  const updated=structuredClone(library);
  updated[bankIndex].channels.forEach((c,i)=>{if(c)c.star=stars.includes(i+1)});
  byId("save").disabled=byId("scanFav").disabled=true;
  try {
    await publishLibrary(updated,editRevision);
    tour=null;
    favourites=stars;
    onlyFavourites=favourites.length>0;
    editor.close();
    if(scan || scanning) start();
    else if(onlyFavourites && !favourites.includes(selected)) tune(favourites[0],true);
    else refresh();
    saveSettings();
  } catch(error) { favAlert.textContent=error.message }
  finally {byId("save").disabled=false;showChoices()}
}
byId("save").onclick=()=>applyFavourites(false);
byId("scanFav").onclick=()=>applyFavourites(true);

function manage(slot,local=false) {
  rememberBank();
  byId("useGroup").textContent=powered?"Save & use":"Save changes";
  const base=revision;
  Library.open(library,bankIndex,async(groups,index)=>{
    await publishLibrary(groups,base);
    tour=null;
    replaceLibrary(groups,index);
  },Number.isInteger(slot)?slot:null,local);
}
function replaceLibrary(groups,index,remote=false,direct=null) {
  if(remote && tour) {
    tour=null;
    scanning=paused=locked=false;
  }
  const frequencies=g=>JSON.stringify(g.channels.map(c=>c && [c.hz,c.mode,c.sid]));
  const changed=!!manual || !!direct || (!remote && bankIndex!==index) || frequencies(bank)!==frequencies(groups[index]);
  library=groups;bankIndex=index;bank=groups[index];
  manual=direct;
  if(direct) {
    bank={...bank,channels:[...bank.channels,direct],selected:bank.channels.length+1,favOnly:false};
  }
  slots=capacity(bank);
  all=populated(bank);
  favourites=all.filter(n=>bank.channels[n-1].star);
  if(changed || (!remote && selected!==bank.selected)) {
    scanning=paused=locked=false;
    skipChannel=0;
    onlyFavourites=bank.favOnly;
    selected=bank.selected;
    flush();
  }
  if(!favourites.length) onlyFavourites=false;
  if(!group().includes(selected)) {
    selected=group()[0];
    locked=false;
    flush();
  }
  buildPlans();
  drawKeys();
  tuneWindow(!remote && !connected);
  if(remote) recorder.restore();
  else if(!tour) recorder.update();
  refresh();
  saveSettings();
}
// The active browser owns the dongle setting. Preview changes while the
// dialog is open, then commit locally or restore the previous setting.
const advanced=byId("advanced"),gainMode=byId("gainMode"),gainSlider=byId("gainSlider");
let gainSteps=[], appliedGain=null, previewGain=manualGain, gainTimer=0;
function sendGain(value) {
  if(socket?.readyState===WebSocket.OPEN) socket.send("gain:"+(value??"auto"));
}
function gainText(value) {
  return Number(value).toFixed(1)+" dB";
}
function renderGain() {
  const available=gainSteps.length>0;
  const manualMode=gainMode.value==="manual";
  gainMode.querySelector('[value="manual"]').disabled=!available && !manualMode;
  gainSlider.disabled=!manualMode || !available;
  byId("gainField").hidden=!manualMode;
  byId("saveGain").disabled=manualMode && !available;
  const label=available?gainText(gainSteps[gainSlider.valueAsNumber]):"Unavailable";
  byId("gainValue").textContent=label;
  gainSlider.setAttribute("aria-valuetext",label);
  byId("gainLive").textContent=!appliedGain?"Waiting for the receiver…":
    !available?"This receiver reports no manual gain steps.":
    appliedGain.applied==="auto"?"Receiver gain is automatic.":
    (appliedGain.manual?"Manual gain · ":"Overload protection · ")+gainText(appliedGain.applied);
}
function positionGain(value) {
  if(!gainSteps.length) return;
  const target=value??(Number.isFinite(appliedGain?.applied)?appliedGain.applied:30);
  gainSlider.max=gainSteps.length-1;
  gainSlider.value=gainSteps.reduce((best,v,i)=>Math.abs(v-target)<Math.abs(gainSteps[best]-target)?i:best,0);
}
function gainReport(state) {
  const changed=String(gainSteps)!==String(state.steps);
  gainSteps=state.steps;
  appliedGain=state;
  if(changed) positionGain(previewGain);
  renderGain();
}
function preview() {
  previewGain=gainMode.value==="manual"?gainSteps[gainSlider.valueAsNumber]:null;
  renderGain();
  clearTimeout(gainTimer);
  gainTimer=setTimeout(()=>sendGain(previewGain),150);
}
gainSlider.oninput=preview;
gainMode.onchange=preview;
byId("openAdvanced").onclick=()=>{
  recorder.edit();
  previewGain=manualGain;
  gainMode.value=manualGain===null?"auto":"manual";
  positionGain(manualGain);
  renderGain();
  advanced.showModal();
};
function finishGain(save) {
  clearTimeout(gainTimer);
  if(save) {
    manualGain=previewGain;
    recorder.save();
    saveSettings();
  }
  previewGain=manualGain;
  sendGain(manualGain);
  advanced.close();
}
byId("saveGain").onclick=()=>finishGain(true);
byId("cancelGain").onclick=()=>finishGain(false);
advanced.oncancel=e=>{e.preventDefault();finishGain(false)};
const bankButton=byId("bank");
bankButton.setAttribute("role","button");
bankButton.setAttribute("aria-haspopup","dialog");
bankButton.tabIndex=0;
bankButton.title="Choose or edit preset groups";
bankButton.onclick=manage;
bankButton.onkeydown=event=>{
  if(event.key==="Enter" || event.key===" ") {event.preventDefault();manage()}
};
const manageLink=document.createElement("button");
manageLink.id="manageLink";
manageLink.textContent="Manage channels and groups";
manageLink.onclick=()=>{editor.close();manage()};
editor.append(manageLink);

// Only the selected channel contributes to this trace. The receiver still
// observes neighbouring presets for scanning and interference rejection.
const trace=document.createElement("canvas");
trace.width=40;
trace.height=120;
trace.setAttribute("aria-hidden","true");
const traceScale=document.createElement("div");
traceScale.className="traceScale";
waterfall.replaceChildren(traceScale,trace);
const traceCtx=trace.getContext("2d",{alpha:false});
const traceLine=traceCtx.createImageData(trace.width,1);
let traceKey="";
function clearTrace() {
  traceCtx.fillStyle="#081625";
  traceCtx.fillRect(0,0,trace.width,trace.height);
}
function syncTrace() {
  if(waterfall.hidden) return;
  const {hz,mode}=bank.channels[selected-1];
  const offset=corrections[selected-blockStart(selected)-1];
  const key=JSON.stringify([bank.name,selected,hz,mode]);
  const centre=((hz+offset)/1e6).toFixed(6)+" MHz";
  if(key===traceKey) {
    traceScale.children[1].textContent=centre;
    return;
  }
  traceKey=key;
  clearTrace();
  waterfall.dataset.channel=manual?"manual":selected;
  waterfall.setAttribute("aria-label","Live waterfall for "+channelName(selected)+", "+frequency(selected));
  const half=({WFM:100,RF:250,DAB:500})[mode]||6.25;
  traceScale.replaceChildren();
  for(const text of ["−"+half+" kHz",centre,"+"+half+" kHz"]) {
    const label=document.createElement("span");
    label.textContent=text;
    traceScale.append(label);
  }
}
function pushRow(frame) {
  const offset=slots*2+(selected-blockStart(selected)-1)*trace.width;
  const pixels=new Uint8Array(frame,offset,trace.width);
  for(let i=0;i<trace.width;i++) {
    const value=pixels[i]/255;
    const j=i*4;
    traceLine.data[j]=6+Math.max(0,value-.56)*530;
    traceLine.data[j+1]=22+value*317;
    traceLine.data[j+2]=62+value*285-Math.max(0,value-.61)*595;
    traceLine.data[j+3]=255;
  }
  traceCtx.drawImage(trace,0,1);
  traceCtx.putImageData(traceLine,0,0);
}
function showWaterfall(open) {
  waterfall.hidden=!open;
  byId("toggle").textContent=open?"Hide waterfall":"Waterfall";
  byId("toggle").setAttribute("aria-expanded",String(open));
  traceKey="";
  syncTrace();
}
byId("toggle").onclick=()=>{
  showWaterfall(waterfall.hidden);
  saveSettings();
  if(!waterfall.hidden) document.querySelector(".radio").scrollIntoView({block:"nearest"});
};
showWaterfall(saved.waterfall===true);
updateVolume();
refresh();

let rowCounter=0;
function offline(message) {
  recorder.finish();
  cancelTuneTimer();
  resetDab();
  if(survey) Search.stop(message);
  help.hidden=false;
  connected=false;
  tuned="";
  locked=false;
  flush();
  gates.fill(0); confirmed.fill(0); bars.fill(0);
  clearTrace();
  corrections.fill(0);
  badge.textContent="OFFLINE";
  byId("caption").textContent=message;
  refresh();
}
function receive(frame) {
  if(typeof frame==="string") {
    if(frame==="tv:pause" || frame==="iptv:pause") {
      if(!tvPaused) {
        recorder.finish();
        tvPaused=true;
        const owner=frame==="iptv:pause"?"Home TV":"Freeview";
          if(survey) Search.stop(owner+" is using this receiver.");
        cancelTuneTimer();
        resetDab();
        flush();
        tuned="";
        help.hidden=true;
        badge.textContent="TV";
        byId("caption").textContent="Radio paused for "+owner;
      }
      return;
    }
    if(frame==="tv:resume") {
      tvPaused=false;
      resetDab();
      lastPacket=performance.now();
      badge.textContent="TUNING";
      byId("caption").textContent="Returning to radio…";
      return;
    }
    if(frame.startsWith("gain:")) {gainReport(JSON.parse(frame.slice(5)));return}
    if(frame.startsWith("tuned:")) {
      tuned=frame.slice(6);
      nextStep=performance.now()+260;
      return;
    }
    offline(frame);return;
  }
  // A block from the previous station still proves the receiver is alive.
  // Never play it, update meters or count it as a sample of the new station.
  if(frame.byteLength<16*42) return;
  const t=performance.now();
  lastPacket=t;
  if(tuneTimer || tuned!==desired || !tuned) return;
  if(survey) {
    Search.sample(frame);
    return;
  }
  if(frame.byteLength<slots*42) return;
  const wasConnected=connected;
  const oldChannel=selected, oldPhase=phase;
  if(!connected || badge.textContent!=="LIVE") {
    help.hidden=true;
    badge.textContent="LIVE";
    connected=true;
  }
  bars.set(new Uint8Array(frame,0,slots),blockStart(selected));
  detect(frame);
  const before=desired;
  if(!recorder.running && scanning && !paused && !editing() && !editTimer && !movingDrum() && !pickerOpen()) scan(t);
  if(before!==desired) return;
  if(plans[selected]!==desired) {
    tuneWindow();
    phase="SCANNING";
    updatePanel();
    return;
  }
  phase=paused ? "PAUSED" : !scanning ? "HOLD" : !locked ? "SCANNING" : gates[selected-1] ? "RECEIVING" : "WAITING";
  if(!wasConnected || selected!==oldChannel || phase!==oldPhase) {
    updatePanel();
    displayMeter();
  }
  const active=gates[selected-1] && (!scanning || paused || locked) &&
    (!onlyFavourites || favourites.includes(selected));
  const monitor=openSquelch() && new Uint8Array(frame,slots,slots)[selected-blockStart(selected)-1];
  const mode=bank.channels[selected-1].mode;
  const digital=mode==="DAB";
  const decoded=digital && !!new Uint8Array(frame,slots,slots)[selected-blockStart(selected)-1];
  const listening=!scanning || locked || paused;
  const recordable=digital ? decoded && listening : mode!=="RF" && active;
  const audible=recordable || (monitor && mode!=="RF" && !digital);
  const pcm=audible ? selectedPCM(frame) : null;
  // A fully open monitor can play idle hiss. Recording still requires a signal.
  if(recorder.armed && !recorder.running) recorder.push(bank.channels[selected-1],digital?dabInfo?.playing:0,recordable?pcm:null);
  if(player && audio.state==="running") player.port.postMessage(!muted && volume.valueAsNumber?pcm:null);
  if(decoded) dabStarted=true;
  const text=mode==="RF" ? "RF signal only · No audio" :
    digital && dabInfo?.error ? "DAB decoder unavailable" :
    digital && !decoded && bank.channels[selected-1].sid && t-dabSince>10000 && !dabStarted ? "Station unavailable" :
    digital && !decoded ? dabStarted ? "Waiting for audio…" :
      t-dabSince<10000 ? (dabInfo?.playing?"Starting audio…":bank.channels[selected-1].sid?"Tuning…":"Finding stations…") :
      dabInfo?.stations.length ? "Try another station" : "No stations decoded" :
    audioFailed ? "Audio unavailable. Tap to retry." :
    !audio || audio.state!=="running" ? (digital?"Tap a station to listen":"Tap a channel or Scan to listen") :
    digital && bank.channels[selected-1].sid ? "DAB · Receiving" :
    digital ? "DAB · "+(dabInfo?.stations.length>1?dabInfo.stations.length+" stations":"1 station") :
    active && (!scanning || paused) ? "Receiving" : "";
  if(byId("caption").textContent!==text) byId("caption").textContent=text;
  if(rowCounter++%3===0) displayMeter();
  if(!waterfall.hidden) pushRow(frame);
}
let reconnectTimer;
const standby=document.createElement("div");
standby.id="standby";
standby.innerHTML='<span>Power off · Receiver released</span><button class="main" aria-haspopup="dialog">Manage channels and groups</button>';
standby.querySelector("button").onclick=()=>manage();
radioPanel.querySelector(".screen").append(standby);
function setPower(on){
  if(!on && powered) recorder.release();
  powered=on;
  try {sessionStorage.setItem("easy-sdr-power",on?"on":"off")} catch {}
  if(!on && byId("freeview").open) byId("freeview").close();
  updatePower();
  if(on){
    recorder.restore();
    badge.textContent="TUNING";
    byId("caption").textContent="";
    refresh();
    enableAudio();
    connect();
  } else {
    clearTimeout(reconnectTimer);
    const previous=socket;
    socket=null;
    previous?.close(1000,"Power off");
    scanning=paused=tvPaused=false;
    tour=null;
    offline("");
    help.hidden=true;
    badge.textContent="OFF";
    byId("announcement").textContent="Power off. This tab has released the receiver.";
    if(audio?.state==="running") audio.suspend();
  }
}
function updatePower(){
  recorder.power(powered);
  radioPanel.classList.toggle("poweredOff",!powered);
  const label=powered?"Power off and release this receiver":"Power on";
  for(const button of document.querySelectorAll(".powerKey")){
    button.setAttribute("aria-label",label);
    button.title=label;
    button.setAttribute("aria-pressed",String(powered));
  }
  if(byId("openTV")) byId("openTV").disabled=!powered;
  for(const control of radioPanel.querySelectorAll(":scope > :not(header,footer,.screen,.sr-only),.screen > :not(#standby),footer > :not(#openAdvanced)")){
    control.inert=!powered;
  }
}
function connect() {
  if(!powered) return;
  clearTimeout(reconnectTimer);
  const ws=socket=new WebSocket("ws://"+streamHost+"/stream");
  socket.binaryType="arraybuffer";
  ws.onopen=()=>{if(ws!==socket)return;requestedMonitor=null;requestAudio();sendGain(advanced.open?previewGain:manualGain);tuneWindow(true)};
  ws.onmessage=event=>{if(ws===socket) receive(event.data)};
  ws.onclose=()=>{
    if(ws!==socket || !powered) return;
    gainSteps=[];appliedGain=null;renderGain();
    offline(streamHost===location.host ? "Reconnecting to the scanner…" : "Start the receiver helper on this computer.");
    reconnectTimer=setTimeout(connect,2000);
  };
}
setInterval(()=>{
  if(connected && !tvPaused && performance.now()-lastPacket>3000) {
    offline("Waiting for the receiver…");
    socket.close();
  }
},1000);
if(powered) connect();
else setPower(false);

// The host owns channel definitions and stars. Each browser keeps its audio,
// active group and listening position. Never upload stale data on reconnect.
let librarySocket, revision=0, pending=null, deferred=null, joined=false;
function editing() {return byId("freeview").open || advanced.open || byId("finder").open || editor.open || byId("library").open || quickDialog.open || tuneDialog.open}
function applySnapshot(snapshot) {
  if(editing()) {
    deferred=snapshot;
    return;
  }
  rememberBank();
  const groups=Library.validate(snapshot.groups);
  for(const g of groups) {
    const old=library.find(b=>b.name===g.name);
    const current=old?.channels[old.selected-1];
    if(current?.mode==="DAB") {
      const id=current.sid||dabChoices.get(String(current.hz));
      const pos=g.channels.findIndex(c=>c && (id?c.sid===id:c.hz===current.hz));
      if(pos>=0) g.selected=pos+1;
    } else if(old && g.channels[old.selected-1]) g.selected=old.selected;
    g.favOnly=!!old?.favOnly && g.channels.some(c=>c?.star);
  }
  // Keep existing scan selections and the current frequency when the old
  // numbered ranges are replaced with consolidated national groups.
  const mergedName=name=>{
    if(groups.some(g=>g.name===name)) return name;
    if(name==="UK DAB Radio · Signal only" || /^Local DAB( \d+)?$/.test(name)) return "UK DAB Radio";
    if(["UK Marine · 01-28","UK Marine · 60-88","UK Marine · Coast & marinas"].includes(name)) return "UK Marine";
    if(["UK Amateur radio · 2 m","UK Amateur · 2 m repeaters","UK Amateur · 70 cm"].includes(name)) return "UK Amateur radio";
    return name;
  };
  tourNames=[...new Set(tourNames.map(mergedName))];
  const activeName=mergedName(bank.name);
  let index=groups.findIndex(g=>g.name===activeName);
  if(index>=0 && activeName!==bank.name) {
    const current=library[bankIndex].channels[manual?library[bankIndex].selected-1:selected-1];
    const id=current?.sid || (current?.mode==="DAB" && dabChoices.get(String(current.hz)));
    const match=groups[index].channels.findIndex(c=>id?c?.sid===id:c?.hz===current?.hz);
    if(match>=0) groups[index].selected=match+1;
    groups[index].favOnly=onlyFavourites && !!groups[index].channels[match]?.star;
  }
  const fm=groups.findIndex(g=>g.name==="UK FM Radio");
  if(fm>=0) {
    const oldRange=name=>/^UK FM Radio · \d+\.\d-\d+\.\d$/.test(name);
    tourNames=[...new Set(tourNames.map(name=>oldRange(name)?"UK FM Radio":name))];
    if(index<0 && oldRange(bank.name)) {
      index=fm;
      const hz=bank.channels[selected-1]?.hz;
      const match=groups[fm].channels.findIndex(c=>c?.hz===hz);
      if(match>=0) groups[fm].selected=match+1;
    }
  }
  revision=snapshot.revision;
  shared=true;
  replaceLibrary(groups,index<0?0:index,true,index<0?null:manual);
}
function catchUp() {
  if(!deferred || editing()) return;
  const snapshot=deferred;
  deferred=null;
  if(snapshot.revision>=revision) applySnapshot(snapshot);
}
byId("finder").addEventListener("close",catchUp);
quickDialog.addEventListener("close",catchUp);
tuneDialog.addEventListener("close",catchUp);
advanced.addEventListener("close",catchUp);
editor.addEventListener("close",catchUp);
byId("library").addEventListener("close",catchUp);
function publishLibrary(groups,base) {
  return new Promise((resolve,reject)=>{
    if(!joined || pending || librarySocket.readyState!==WebSocket.OPEN)
      throw new Error("The preset library is reconnecting. Try saving again in a moment.");
    if(deferred || base!==revision)
      throw new Error("Another browser updated the presets. Cancel and reopen to get the latest list.");
    pending={resolve,reject};
    librarySocket.send(JSON.stringify({action:"save",revision:base,groups}));
  });
}
function connectLibrary() {
  librarySocket=new WebSocket("ws://"+location.host+"/library");
  librarySocket.onopen=()=>{
    librarySocket.send(JSON.stringify({action:"join",groups:library,
      migrate:!shared && !!(saved.groups || saved.stars?.length)}));
  };
  librarySocket.onmessage=event=>{
    const snapshot=JSON.parse(event.data);
    if(snapshot.error) {
      if(pending) pending.reject(new Error(snapshot.error));
      else byId("bank").title="Could not load shared presets. "+snapshot.error;
      pending=null;
      return;
    }
    if(snapshot.reply && pending) {
      revision=snapshot.revision;
      pending.resolve();
      pending=null;
      return;
    }
    joined=true;
    applySnapshot(snapshot);
  };
  librarySocket.onclose=()=>{
    joined=false;
    pending?.reject(new Error("The connection closed. Check the list before saving again."));
    pending=null;
    setTimeout(connectLibrary,1800);
  };
}
connectLibrary();

// Streaming is managed by the receiver, even when Docker hosts the browser UI.
(()=>{
  const panel=byId("homeTV"), status=byId("homeTVStatus"), toggle=byId("toggleHome");
  const password=byId("homePass"), user=byId("homeUser"), reveal=byId("revealHome");
  const edit=byId("editHome"), save=byId("saveHome"), rtsp=byId("rtspEnabled");
  const keys=byId("privateLinks"), list=byId("homePlaylist"), groups=byId("rtspGroup");
  const channels=byId("rtspChannel"), note=byId("copyStatus"), fallback=byId("stationFallback");
  let state, connection, poll, links=[], editingLogin=false;
  function hidePassword(){
    password.type="password";
    reveal.textContent="Show password";
  }
  function editing(value){
    editingLogin=value;
    user.readOnly=password.readOnly=!value;
    edit.textContent=value?"Cancel":"Edit login";
    save.hidden=byId("homeEditInfo").hidden=!value;
    byId("homeError").textContent="";
    hidePassword();
    if(value){
      password.value="";
      password.placeholder="Enter new password";
      user.focus();
    } else {
      password.value=state?.password||"";
      user.value=state?.username||"";
    }
  }
  function change(action){
    if(connection?.readyState!==WebSocket.OPEN) return;
    toggle.disabled=rtsp.disabled=save.disabled=true;
    hidePassword();
    connection.send(action);
  }
  function refreshChannels(){
    const current=channels.value;
    channels.replaceChildren(...links.filter(item=>item[1]===groups.value)
      .map(([id,,name])=>new Option(name,id)));
    if([...channels.options].some(o=>o.value===current)) channels.value=current;
    byId("copyStation").disabled=!channels.options.length;
    note.textContent="";
    fallback.hidden=true;
  }
  function updateLink(){
    list.value=state?.rtsp?state.url+"/tv.m3u":"";
    fallback.value="";
    fallback.hidden=true;
    note.textContent="";
  }
  async function copy(url,field){
    try {
      await navigator.clipboard.writeText(url);
      note.textContent=field===list?"Playlist URL copied":url.endsWith("/tv.xml")?"Guide URL copied":"Channel URL copied";
    } catch {
      field.hidden=false;
      field.value=url;
      field.select();
      note.textContent="Select Copy to copy the highlighted URL.";
    }
  }
  groups.onchange=refreshChannels;
  channels.onchange=keys.onchange=updateLink;
  byId("copyStation").onclick=()=>{
    const entry=links.find(item=>String(item[0])===channels.value);
    if(entry) copy("rtsp://"+state.host+":"+state.rtspPort+"/live/"+entry[0]+(keys.checked?"/"+entry[3]:""),fallback);
  };
  byId("copyPlaylist").onclick=()=>copy(list.value,list);
  byId("copyGuideURL").onclick=()=>copy(state.url+"/tv.xml",fallback);
  byId("saveEmbyIP").onclick=()=>{
    const address=byId("embyIP").value.trim();
    byId("embyResult").textContent="";
    change("emby:"+address);
  };
  byId("getPlaylist").onclick=()=>connection.send(keys.checked?"download":"downloadPrompt");
  rtsp.onchange=()=>change(rtsp.checked?"rtspOn":"rtspOff");
  byId("openHomeTV").onclick=()=>{
    panel.showModal();
    status.textContent="Checking receiver…";
    toggle.disabled=true;
    const ws=connection=new WebSocket("ws://"+streamHost+"/home-tv");
    ws.onopen=()=>ws.send("status");
    ws.onmessage=e=>{
      if(ws!==connection) return;
      const m=JSON.parse(e.data);
      if(m.m3u){
        const a=document.createElement("a");
        a.href=URL.createObjectURL(new Blob([m.m3u],{type:"audio/x-mpegurl"}));
        a.download="Easy-SDR-RTSP.m3u";
        a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),5000);
        return;
      }
      if(m.links){
        links=m.links;
        groups.replaceChildren(...[...new Set(links.map(entry=>entry[1]))].map(name=>new Option(name,name)));
        refreshChannels();
        return;
      }
      toggle.disabled=rtsp.disabled=save.disabled=false;
      if(m.invalid){
        byId(editingLogin?"homeError":"embyResult").textContent=m.error;
        return;
      }
      const changed=state?.rtsp!==m.rtsp || state?.url!==m.url || m.saved || state?.password!==m.password;
      if(!state || state.emby!==m.emby || m.embySaved){
        byId("embyIP").value=m.emby||"";
        byId("embyResult").textContent=m.embySaved?"Address saved":"";
      }
      if(!state) byId("homeAccount").open=true;
      if(!state || state.username!==m.username || state.password!==m.password || m.saved){
        state=m;
        editing(false);
      }
      state=m;
      toggle.textContent=m.enabled?"Disable streaming":"Enable streaming";
      byId("homeLogin").hidden=!m.enabled;
      byId("homeURL").value=m.url;
      byId("tvAccess").textContent=(m.recent||[]).slice(-1)[0]||"No remote requests since startup.";
      rtsp.checked=m.rtsp;
      byId("rtspOptions").hidden=!m.rtsp;
      if(changed){
        updateLink();
        if(m.rtsp) ws.send("links");
      }
      status.textContent=m.error || (m.enabled?
        (m.viewers.length?"Streaming · "+m.viewers.join(", "):"On · Ready for TVs"):"Streaming is off");
    };
    ws.onclose=()=>{
      if(ws!==connection) return;
      toggle.disabled=true;
      byId("homeLogin").hidden=true;
      status.textContent="Receiver unavailable. Restart Easy SDR and open this screen again.";
    };
    poll=setInterval(()=>{if(ws.readyState===WebSocket.OPEN && !toggle.disabled)ws.send("status")},3000);
  };
  for(const field of panel.querySelectorAll("input[readonly]")) field.onclick=()=>{if(field.readOnly) field.select()};
  reveal.onclick=()=>{
    if(password.type==="text") hidePassword();
    else {password.type="text";reveal.textContent="Hide password"}
  };
  edit.onclick=()=>editing(!editingLogin);
  save.onclick=()=>change("login:"+JSON.stringify({username:user.value,password:password.value}));
  toggle.onclick=()=>change(state.enabled?"disable":"enable");
  byId("closeHome").onclick=()=>panel.close();
  panel.onclose=()=>{
    clearInterval(poll);
    connection?.close();
    connection=state=null;
    links=[];
    byId("homeLogin").hidden=true;
    updateLink();
    editing(false);
  };
})();
if(location.hash==="#streaming"){
  byId("openAdvanced").click();
  byId("openHomeTV").click();
}
