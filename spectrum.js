"use strict";
(()=>{
const $=id=>document.getElementById("s"+id), panel=$("cope"), canvas=$("Chart"),ctx=canvas.getContext("2d");
const open=document.createElement("button");
open.type="button";open.id="openSpectrum";open.title="Signal analyser";
open.setAttribute("aria-label",open.title);open.setAttribute("aria-haspopup","dialog");
open.append(panel.querySelector(".sLogo svg").cloneNode(true));
const boat=document.getElementById("openBoat");boat.before(open);
function visibility(){open.hidden=boat.hidden;if(open.hidden&&panel.open)panel.close()}
new MutationObserver(visibility).observe(boat,{attributes:true,attributeFilter:["hidden"]});visibility();
const text=(id,v)=>{if($(id).textContent!==v)$(id).textContent=v};
const mhz=f=>Number((f/1e6).toFixed(6)).toString();
const spans=[50000,100000,250000,500000,750000,1000000,2000000,5000000,10000000,20500000,30000000];
for(const s of spans)$("Span").add(new Option(s<1e6?s/1000+" kHz":s/1e6+" MHz",s));
let pinnedHz=null,markerTimer;
let ws,heartbeat,settings,network=false,frame,marker,hold=false,maxLevels,vna,area,scale,rows=0,lastPeaks=0,lastRow=0,elapsed=0;
const history=document.createElement("canvas"),hctx=history.getContext("2d");
const colours=[[5,19,39],[9,43,86],[15,102,153],[25,191,190],[136,238,152],[255,217,85],[253,86,56]];
const palette=Array.from({length:256},(_,i)=>{
 const t=i/255*(colours.length-1),a=Math.min(colours.length-2,Math.floor(t));
 return colours[a].map((x,j)=>Math.round(x+(colours[a+1][j]-x)*(t-a)));
});
// An explicit choice follows a USB serial, never the displayed row number.
const choose=$("SelectSDR"),menu=$("Menu"),devices=$("Devices"),confirmBox=$("Confirm");
let receivers=[],target=null,once=null,inventory,pollTimer,pendingChoice;
const findReceiver=key=>receivers.find(r=>r.spectrumKey===key);
const assigned=r=>!["both","spectrum","web"].includes(r.role);
function title(r){
 return "SDR "+(receivers.indexOf(r)+1)+" · "+(r.alias||r.name);
}
function activity(r){
 const freq=r.frequencies||[],mode=r.activity==="Spectrum analyser"?"Analysing":r.activity;
 const src=(r.services||[]).filter(k=>k!=="web").map(k=>services[k]);
 return [...new Set([mode,...src,freq.length?mhz(freq[0])+" MHz"+(freq.length>1?" + "+(freq.length-1):""):""])].filter(Boolean).join(" · ");
}
function updateReadout(){
 const r=findReceiver(target||ws?.key);
 const name=target?(r?title(r):"Selected SDR"):"Automatic";
 const detail=r?[target?(r.alias?r.name:""):r.alias||r.name,r.serial||"No serial",once?"Temporary":""].filter(Boolean).join(" · "):
   target?"Check receiver":"Choose receiver";
 text("Current",name);text("Detail",detail);
 choose.title=name+" · "+detail;
 choose.setAttribute("aria-label","Choose analyser receiver, "+choose.title);
}
function item(key,name,tag,kind,lines,disabled=false){
 let button=[...devices.children].find(b=>b.dataset.key===key);
 if(!button){
   button=document.createElement("button");button.type="button";button.dataset.key=key;
   button.setAttribute("role","radio");
   button.onclick=()=>pick(key);
   devices.append(button);
 }
 button.disabled=disabled;
 button.setAttribute("aria-checked",String(key===(target||"")));
 const make=(el,cls,value)=>{
   const e=document.createElement(el);e.className=cls;e.textContent=value;return e;
 };
 const badge=make("small","sTag",tag);badge.dataset.kind=kind;
 button.replaceChildren(make("b","sReceiverName",name),badge,...lines.filter(a=>a[1]).map(a=>make("small",...a)));
 return button;
}
function renderReceivers(){
 updateReadout();
 if(menu.hidden)return;
 text("Count",receivers.length+" connected");
 if(!confirmBox.hidden)return;
 const buttons=[item("","Automatic",target?"Auto":"Selected",target?"":"live",[
  ["","Prefers a free SDR and respects reservations."]
 ])];
 for(const r of receivers){
  const key=r.spectrumKey,own=ws?.key===key;
  const blocked=r.role==="disabled"||(!own&&r.activity==="Spectrum analyser");
  const tag=blocked?r.role==="disabled"?"Disabled":"In use":own?"Measuring":
    assigned(r)?"Reserved":r.activity==="Idle"?"Available":"In use";
  const details=[r.alias?r.name:"",r.serial?"Serial "+r.serial:"No serial",!r.unique?"USB order only":""].filter(Boolean);
  const info=receiverInfo(r).split("\n")[0];
  const live=own&&frame?(mhz(frame.span)+" MHz span · "+frame.gain+" dB gain"):"";
  const state=own&&frame?"Analysing · "+mhz(frame.centre)+" MHz":activity(r);
  buttons.push(item(key,title(r),tag,own?"live":tag==="Available"?"":"busy",[
   ["",details.join(" · ")],["sActivity",(receiverRoles[r.role]||r.role)+" · "+state],["",live],
   ["",r.unique?info:""],["sNoteLine",r.note]
  ],blocked));
 }
 for(const b of [...devices.children])if(!buttons.includes(b))b.remove();
 buttons.forEach((b,i)=>{if(devices.children[i]!==b)devices.insertBefore(b,devices.children[i]||null)});
}
function stopInventory(){
 clearTimeout(pollTimer);
 const old=inventory;inventory=null;old?.close();
}
function refreshReceivers(){
 stopInventory();
 if(network||!panel.open)return;
 const sock=inventory=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+"/receivers");
 function query(){
   if(sock===inventory&&sock.readyState===1){
    sock.send("status");pollTimer=setTimeout(()=>sock.close(),6000);
   }
 }
 sock.onopen=query;
 sock.onmessage=e=>{
   if(sock!==inventory)return;
   clearTimeout(pollTimer);
   receivers=JSON.parse(e.data).receivers||[];
   renderReceivers();
   if(menu.hidden)stopInventory();else pollTimer=setTimeout(query,2500);
 };
 sock.onclose=()=>{
   if(sock!==inventory)return;
   clearTimeout(pollTimer);
   if(!menu.hidden){text("Count","Reconnecting…");pollTimer=setTimeout(refreshReceivers,3000)}
 };
}
function hideMenu(focus=false){
 stopInventory();
 menu.hidden=confirmBox.hidden=true;devices.hidden=false;pendingChoice=null;
 choose.setAttribute("aria-expanded","false");
 if(focus)choose.focus();
}
function showMenu(){
 menu.hidden=false;
 choose.setAttribute("aria-expanded","true");
 renderReceivers();refreshReceivers();
 (devices.querySelector('[aria-checked=true]:enabled')||devices.firstChild).focus();
}
function switchTo(key,permission=null){
 hideMenu(true);
 if(ws && (key===target||(!permission&&key&&key===ws.key))){
  target=key;updateReadout();return;
 }
 disconnect();target=key;once=permission;
 updateReadout();start();
}
function pick(key){
 if(!key){switchTo(null);return}
 const r=findReceiver(key);
 if(!r||r.role==="disabled")return;
 if(key!==ws?.key&&(assigned(r)||r.activity!=="Idle")){
   pendingChoice={key,role:r.role};
   text("Question","Use "+title(r)+" once?");
   const effect=r.activity==="Idle"?"This may interrupt new requests.":"This will interrupt "+activity(r)+".";
   text("Consequence","Assigned to "+receiverRoles[r.role]+". "+effect+" Your saved assignment stays the same. Freeze, switch to VNA files or close the analyser to release it.");
   devices.hidden=true;confirmBox.hidden=false;$("Cancel").focus();
   return;
 }
 switchTo(key);
}
$("Use").onclick=()=>{
 const {key,role}=pendingChoice;
 const r=findReceiver(key);
 if(!r||r.role!==role||r.activity==="Spectrum analyser"){
   $("Cancel").click();text("Count","Receiver changed");return;
 }
 switchTo(key,role);
};
$("Cancel").onclick=()=>{
 pendingChoice=null;devices.hidden=false;confirmBox.hidden=true;showMenu();
};
choose.onclick=()=>menu.hidden?showMenu():hideMenu(true);
$("Picker").onkeydown=e=>{
 if(e.key==="Escape"&&!menu.hidden){
   e.preventDefault();e.stopPropagation();hideMenu(true);return;
 }
 if(!["ArrowUp","ArrowDown","Home","End"].includes(e.key)||!confirmBox.hidden)return;
 e.preventDefault();
 if(menu.hidden){showMenu();return}
 const choices=[...devices.querySelectorAll("button:enabled")];
 const index=choices.indexOf(document.activeElement);
 const next=e.key==="Home"?0:e.key==="End"?choices.length-1:index+(e.key==="ArrowUp"?-1:1);
 choices[(next+choices.length)%choices.length].focus();
};
panel.addEventListener("pointerdown",e=>{if(!menu.hidden&&!$("Picker").contains(e.target))hideMenu()});
panel.addEventListener("focusin",e=>{if(!menu.hidden&&!$("Picker").contains(e.target))hideMenu()});
function endReceiver(){
 hideMenu();disconnect();target=null;receivers=[];devices.replaceChildren();updateReadout();
}

function addRow(f){
 const w=f.levels.length;
 if(history.width!==w||!rows){history.width=w;history.height=240;rows=0}
 const row=hctx.createImageData(w,1);
 f.levels.forEach((v,i)=>{
   const c=palette[Math.max(0,Math.min(255,Math.round((v/10-scale.base)*255/46)))];
   row.data.set(c,i*4);row.data[4*i+3]=255;
 });
 hctx.drawImage(history,0,1);hctx.putImageData(row,0,0);rows=Math.min(240,rows+1);
}
function notice(msg=""){$("Notice").hidden=!msg;text("Notice",msg)}
function setStatus(label,ok=true){text("Status",label);$("Status").style.color=ok?"var(--mint)":"var(--gold)"}
function clear(){
 marker=frame=area=scale=maxLevels=null;rows=lastPeaks=lastRow=0;
 for(let i=0;i<4;i++)text("Value"+i,"—");
 $("Save").disabled=$("Peak").disabled=$("Move").disabled=true;
 $("Peaks").replaceChildren();$("Warning").hidden=true;text("Info","");text("Delta","Following the strongest signal");
 ctx.clearRect(0,0,canvas.width,canvas.height);
}
function syncPeak(){
 const tracking=pinnedHz===null;
 $("Peak").setAttribute("aria-pressed",String(tracking));
 $("Peak").title=tracking?"Stop following the strongest signal":"Follow the strongest signal";
 text("Label0",tracking?"Peak · MHz":"Marker · MHz");
 text("Label1",tracking?"Peak level":"Level");
}
function sendSettings(){
 clearTimeout(markerTimer);
 if(ws?.readyState===1)ws.send(JSON.stringify({...settings,marker:pinnedHz,receiver:target,override:once}));
}
function setMarker(hz){
 marker=hz;
 if(!network){
  pinnedHz=hz;syncPeak();
  // Coalesce drag events. A marker change never retunes the receiver.
  clearTimeout(markerTimer);
  markerTimer=setTimeout(sendSettings,65);
 }
 draw();
}
function disconnect(){
 clearTimeout(markerTimer);
 clearInterval(heartbeat);
 const old=ws;ws=null;old?.close();text("Pause","Resume");
 if(once){target=null;once=null}
 updateReadout();
}
function fail(message){
 disconnect();setStatus("Stopped",false);notice(message);text("Pause","Retry");
}
function start(){
 if(network||!panel.open)return;
 clear();
 const {centre,span}=settings;
 if(pinnedHz!==null && (pinnedHz<centre-span/2 || pinnedHz>=centre+span/2))pinnedHz=centre;
 marker=pinnedHz;syncPeak();
 text("Delta",marker===null?"Following the strongest signal":"Fixed marker");
 text("Trace","Live");notice("Opening receiver…");setStatus("Connecting",false);text("Pause","Freeze");
 if(ws){sendSettings();return}
 const sock=ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+"/spectrum");
 sock.onopen=()=>{
   if(ws!==sock)return;
   sendSettings();
   heartbeat=setInterval(()=>{if(sock.readyState===1)sock.send("ping")},4000)
 };
 sock.onclose=()=>{if(ws===sock)fail("Receiver disconnected. Press Retry to reconnect.")};
 sock.onmessage=e=>{
   if(ws!==sock)return;
   const d=JSON.parse(e.data);
   if(d.error){fail(d.error);return}
   if(d.status==="acquiring"){notice("Waiting for the receiver to switch…");return}
   if(d.status==="live"){sock.receiver=d.device;sock.key=d.receiver;refreshReceivers();setStatus("Live · SDR "+d.device);notice("Measuring…");return}
   if(d.centre!==settings.centre||d.span!==settings.span||d.requested!==settings.gain)return;
   setStatus("Live · SDR "+sock.receiver);notice();const now=performance.now();elapsed=lastRow?now-lastRow:0;lastRow=now;
   const lo=d.centre-d.span/2;
   const values=d.levels.map(x=>x/10),top=Math.max(...values);
   frame={...d,lo,hi:lo+d.span,values,fft:d.bins.map(i=>lo+i*d.bin),peak:values.indexOf(top)};
   if(hold)maxLevels=values.map((v,i)=>Math.max(v,maxLevels?.[i]??-Infinity));
   if(!scale)scale={base:d.floor-5,low:Math.floor((d.floor-10)/10)*10,high:Math.min(0,Math.ceil((d.floor+53)/10)*10)};
   scale.high=Math.max(scale.high,Math.ceil((top+4)/10)*10);
   addRow(frame);
   if(!lastPeaks||now-lastPeaks>1100){peaks();lastPeaks=now}
   text("Info","250 Hz bins · "+d.gain+" dB gain"+(elapsed?" · "+Math.round(elapsed)+" ms":"")+(d.span>750000?" sweep":""));
   $("Warning").hidden=d.clip<.05;
   text("Warning","Input clipping · "+d.clip.toFixed(2)+"% of samples. Lower RF gain.");
   $("Peak").disabled=$("Move").disabled=$("Save").disabled=false;
   draw();
 };
}
// Keep the last manual range independent of the radio, quick tunes and peak tracking.
const rangeKey="easy-sdr-spectrum-range-v1";
function validRange(centre,span){
 return Number.isSafeInteger(centre)&&spans.includes(span)&&centre-span/2>=24e6&&centre+span/2<=1766e6;
}
let manualRange=null;
try{
 const range=JSON.parse(localStorage.getItem(rangeKey));
 if(range&&validRange(range.centre,range.span))manualRange=range;
}catch{} // Private browsers can still remember the range in this tab.
function change(centre,span,remember=false){
 centre=Math.round(centre);span=+span;
 if(!validRange(centre,span)){
  $("Warning").hidden=false;text("Warning","Keep the full range between 24 and 1766 MHz.");$("Centre").focus();$("Centre").setCustomValidity("The span extends outside 24–1766 MHz.");$("Centre").reportValidity();return;
 }
 $("Centre").setCustomValidity("");
 if(remember){
  manualRange={centre,span};
  try{localStorage.setItem(rangeKey,JSON.stringify(manualRange))}catch{}
 }
 settings={centre,span,gain:+$("Gain").value};
 $("Centre").value=mhz(centre);$("Span").value=span;
 $("In").disabled=span===spans[0];$("Out").disabled=span===spans.at(-1);
 $("Preset").value=[...$("Preset").options].find(o=>o.value===centre+"/"+span)?.value||"";
 start();
}
function presets(){
 const current=manual?.hz||bank.channels[selected-1]?.hz||446006250;
 const hz=bank.channels.filter(Boolean).map(c=>c.hz).filter(x=>x>=24e6&&x<=1766e6);
 const group=hz.length?Math.min(...hz):current, high=hz.length?Math.max(...hz):current;
 const entries=[["Current channel",current,500000],[bank.name,Math.round((group+high)/2),spans.find(s=>s>high-group+30000)],
 ["PMR446",446100000,250000],["UK CB",27796250,500000],["US / CEPT CB",27185000,500000],
 ["Broadcast FM",97750000,20500000],["Airband",127500000,20500000],["Marine VHF",159000000,10000000],["AIS",162000000,100000],["ADS-B",1090000000,2000000]];
 $("Preset").replaceChildren(new Option("Custom range",""));
 for(const [name,f,s] of entries)if(s&&f-s/2>=24e6&&f+s/2<=1766e6)$("Preset").add(new Option(name,f+"/"+s));
 if(manualRange){
  change(manualRange.centre,manualRange.span);
  return;
 }
 const first=$("Preset").options[1].value.split("/");change(+first[0],+first[1]);
}
$("Centre").oninput=()=>$("Centre").setCustomValidity("");
$("Preset").onchange=()=>{if($("Preset").value)change(...$("Preset").value.split("/").map(Number))};
$("Form").onsubmit=e=>{e.preventDefault();change(+$("Centre").value*1e6,$("Span").value,true)};
$("Gain").onchange=()=>{change(settings.centre,settings.span)};
function zoom(step){
 const span=spans[spans.indexOf(settings.span)+step];if(span)change(marker??settings.centre,span)
}
$("In").onclick=()=>zoom(-1);$("Out").onclick=()=>zoom(1);
$("Pause").onclick=()=>{
 if(!ws){start();return}
 disconnect();setStatus("Frozen",false);text("Trace","Frozen");
 if(!frame)notice("Paused. Press Resume to measure.");
};
$("Hold").onclick=()=>{
 hold=!hold;maxLevels=hold?frame?.values.slice():null;
 $("MaxLabel").hidden=!hold;$("Hold").setAttribute("aria-pressed",hold);draw();
};
$("Peak").onclick=()=>{
 if(frame&&!network)setMarker(pinnedHz===null?frame.fft[frame.peak]:null);
};
$("Move").onclick=()=>change(marker??frame.fft[frame.peak],settings.span);
function peaks(){
 const f=frame,list=[];
 const candidates=f.values.map((v,i)=>i).filter(i=>f.values[i]>=f.floor+8).sort((a,b)=>f.values[b]-f.values[a]);
 for(const i of candidates){
  if(list.every(j=>Math.abs(f.fft[j]-f.fft[i])>=Math.max(4000,f.span/80)))list.push(i);
  if(list.length===4)break;
 }
 if(!list.length){text("Peaks","No peaks above 8 dB");return}
 if(!$("Peaks").childElementCount)$("Peaks").replaceChildren();
 for(let j=0;j<list.length;j++){
   const i=list[j],freq=f.fft[i],b=$("Peaks").children[j]||document.createElement("button");
   if(!b.parentNode)$("Peaks").append(b);
   b.textContent=mhz(freq)+" MHz";const s=document.createElement("span");s.textContent="+"+(f.values[i]-f.floor).toFixed(1)+" dB";b.append(s);
   b.onclick=()=>setMarker(freq);
 }
 while($("Peaks").childElementCount>list.length)$("Peaks").lastChild.remove();
}
function nearest(values,target){
 let a=0,b=values.length-1;
 while(b-a>1){const m=(a+b)>>1;if(values[m]<target)a=m;else b=m}
 return Math.abs(values[a]-target)<=Math.abs(values[b]-target)?a:b;
}
function draw(){
 if(!panel.open||!frame)return;
 const f=frame,w=canvas.clientWidth,h=canvas.clientHeight,dpr=Math.min(2,devicePixelRatio||1);
 if(w<80||h<90)return;
 if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr)}
 ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
 const left=54,right=w-22,top=31,bottom=network?h-41:Math.round(h*.59),wf=bottom+33;
 const x=freq=>left+(freq-f.lo)/(f.hi-f.lo)*(right-left);
 const y=v=>Math.min(bottom,Math.max(top,bottom-(v-scale.low)/(scale.high-scale.low)*(bottom-top)));
 area={left,right,top,bottom};
 const mark=marker==null?f.peak:nearest(f.fft,marker);
 const hz=marker??f.fft[mark];
 // In wide sweeps the strongest bin within a display column can move.
 const level=!network&&marker!=null&&f.marker===marker?f.markerLevel:f.values[mark];
 const mx=x(hz),my=y(level);
 function line(a,b,c,d,col,dash=[]){
   ctx.strokeStyle=col;ctx.setLineDash(dash);ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();ctx.setLineDash([]);
 }
 function label(str,a,b,align="left",col="#9bb6c5"){
   ctx.fillStyle=col;ctx.textAlign=align;ctx.fillText(str,a,b);
 }
 ctx.font="12px ui-monospace,Consolas,monospace";ctx.lineWidth=1;
 ctx.fillStyle="#08141e";ctx.fillRect(left,top,right-left,bottom-top);
 const steps=bottom-top<225?4:6;
 for(let i=0;i<=steps;i++){
   const value=scale.low+i*(scale.high-scale.low)/steps,py=y(value);
   line(left,py,right,py,"#233947");label(Number(value.toFixed(1)),left-10,py+4,"right");
 }
 const columns=Math.max(2,Math.min(10,Math.floor((right-left)/94)));
 for(let i=0;i<=columns;i++){
   const freq=f.lo+i*(f.hi-f.lo)/columns,px=x(freq);
   line(px,top,px,bottom,"#223643");
   label(Number((freq/1e6).toFixed(f.hi-f.lo<1e6?5:3)),px,bottom+20,i===0?"left":i===columns?"right":"center");
 }
 label(network?f.unit:"dBFS",left-10,20,"right");label("MHz",right,20,"right");
 function trace(levels,colour,fill=false){
   ctx.lineWidth=1.45;ctx.beginPath();
   for(let i=0;i<levels.length;i++)ctx.lineTo(x(f.fft[i]),y(levels[i]));
   ctx.strokeStyle=colour;ctx.stroke();
   if(fill){
    ctx.lineTo(x(f.fft.at(-1)),bottom);ctx.lineTo(x(f.fft[0]),bottom);ctx.closePath();
    const g=ctx.createLinearGradient(0,top,0,bottom);g.addColorStop(0,"#ffdc6c34");g.addColorStop(1,"#ffdc6c02");
    ctx.fillStyle=g;ctx.fill();
   }
   ctx.lineWidth=1;
 }
 if(!network){
   const wh=h-wf-28;
   ctx.fillStyle="#07121b";ctx.fillRect(left,wf,right-left,wh);
   const n=Math.min(240,Math.max(1,Math.round(wh/2)));
   ctx.drawImage(history,0,0,history.width,n,left,wf,right-left,wh);
   const bar=ctx.createLinearGradient(left+60,0,right-60,0);
   colours.forEach((c,i)=>bar.addColorStop(i/(colours.length-1),"rgb("+c.join(",")+")"));
   ctx.fillStyle=bar;ctx.fillRect(left+60,h-15,right-left-120,5);
   label(Math.round(scale.base)+" dB",left,h-8);
   label(Math.round(scale.base+46)+" dB",right,h-8,"right");
   label("Now",left-10,wf+12,"right");
   if(elapsed&&rows*wh/n>32)label("−"+(Math.min(n,rows)*elapsed/1000).toFixed(elapsed<200?1:0)+"s",left-10,wf+Math.min(wh-2,rows*wh/n),"right");
   line(left,y(f.floor),right,y(f.floor),"#87bad2a0",[4,5]);
   if(maxLevels)trace(maxLevels,"#b59bfa");
   text("Value0",(hz/1e6).toFixed(6));text("Value1",level.toFixed(1)+" dBFS");
   text("Value2",(level-f.floor).toFixed(1)+" dB");text("Value3",f.floor.toFixed(1)+" dBFS");
   text("Trace",ws?"Live":"Frozen");
   const delta=(hz-f.centre)/1000;
   text("Delta",(marker==null?"Tracking · ":"Fixed · ")+(delta>0?"+":"")+Number(delta.toFixed(3))+" kHz from centre");
 }else vStats(mark);
 trace(f.values,"#ffdc6c",true);
 const ink=marker==null?"#ffdc6c":"#74f6d6";
 line(mx,top,mx,network?bottom:h-28,ink+"bb",[4,4]);
 ctx.beginPath();ctx.arc(mx,my,4.5,0,2*Math.PI);ctx.fillStyle=ink;ctx.fill();ctx.strokeStyle="#061721";ctx.stroke();
 const tag=mhz(hz)+" MHz",tw=ctx.measureText(tag).width+18,tx=Math.min(right-35-tw,Math.max(left,mx-tw/2));
 ctx.beginPath();ctx.roundRect(tx,5,tw,21,5);ctx.fillStyle=ink;ctx.fill();
 label(tag,tx+tw/2,20,"center","#07191e");
}
function place(e){
 if(!frame||!area)return;
 const px=e.clientX-canvas.getBoundingClientRect().left;
 const f=frame,target=f.lo+(f.hi-f.lo)*Math.min(1,Math.max(0,(px-area.left)/(area.right-area.left)));
 let best=nearest(f.fft,target);
 if(!network){
  const radius=f.span*5/(area.right-area.left);
  for(let j=0;j<f.values.length;j++)if(Math.abs(f.fft[j]-target)<radius&&f.values[j]>f.values[best])best=j;
 }
 setMarker(f.fft[best]);
}
canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);place(e)};
canvas.onpointermove=e=>{if(canvas.hasPointerCapture(e.pointerId))place(e)};
new ResizeObserver(draw).observe(canvas);
function parseTouchstone(source,two){
 let spec=null,nums=[];
 const reject=()=>{throw Error("Choose a Touchstone 1.x S-parameter file with ascending frequencies.")};
 for(const row of source.split(/\r?\n/)){
  const s=row.split("!")[0].trim().toUpperCase();if(!s)continue;
  if(s.startsWith("#")){
   if(spec||nums.length)reject();
   const match=s.match(/^#\s*(HZ|KHZ|MHZ|GHZ)\s+S\s+(RI|MA|DB)(?:\s+R\s+(\S+))?$/);
   if(!match)reject();
   spec={unit:({HZ:1,KHZ:1e3,MHZ:1e6,GHZ:1e9})[match[1]],fmt:match[2],z:Number(match[3]??50)};
   if(!(spec.z>0&&Number.isFinite(spec.z)))reject();
  }else{
   if(!spec)reject();
   for(const n of s.split(/\s+/)){if(!Number.isFinite(Number(n)))reject();nums.push(Number(n))}
  }
 }
 const stride=two?9:3,points=[];
 if(nums.length<stride*2||nums.length%stride||nums.length>stride*50000)reject();
 for(let i=0;i<nums.length;i+=stride){
   const hz=spec.unit*nums[i];
   if(hz<0||hz>1e13||hz<=points.at(-1)?.hz)reject();
   const values=[];
   for(let j=i+1;j<i+stride;j+=2){
    const a=nums[j],b=nums[j+1],ri=spec.fmt==="RI";
    const mag=ri?Math.hypot(a,b):spec.fmt==="DB"?10**(a/20):a;
    const rad=ri?Math.atan2(b,a):b*Math.PI/180;
    if(!Number.isFinite(mag)||!Number.isFinite(rad)||mag<0||mag>1e10)reject();
    const r=mag*Math.cos(rad),q=mag*Math.sin(rad),den=(1-r)**2+q*q;
    values.push({db:20*Math.log10(Math.max(mag,1e-12)),phase:Math.atan2(q,r)*180/Math.PI,
      swr:mag<1?(1+mag)/(1-mag):Infinity,real:spec.z*(1-mag*mag)/den,imag:spec.z*2*q/den});
   }
   points.push({hz,values});
 }
 return {...spec,two,points};
}
function vStats(index){
 const row=vna.points[index],val=row.values[+$("Param").value],reflect=[0,3].includes(+$("Param").value);
 const swr=Number.isFinite(val.swr)?val.swr.toFixed(2)+":1":"Out of range";
 const impedance=Number.isFinite(val.real)?val.real.toFixed(1)+(val.imag>=0?" + j":" − j")+Math.abs(val.imag).toFixed(1)+" Ω":"Open";
 const vals=[mhz(row.hz),val.db.toFixed(2)+" dB",val.phase.toFixed(1)+"°",reflect?swr:vna.z+" Ω"];
 vals.forEach((v,i)=>text("Value"+i,v));
 text("Label3",reflect?"VSWR":"Reference");
 text("VDetails",reflect?"Return loss  "+(-val.db).toFixed(2)+" dB\nImpedance  "+impedance:"Magnitude  "+val.db.toFixed(2)+" dB\nPhase  "+val.phase.toFixed(2)+"°");
}
function showFile(reset){
 const p=+$("Param").value,reflection=p===0||p===3;
 if(reset){
   $("Metric").replaceChildren(new Option("Magnitude · dB","db"),new Option("Phase · degrees","phase"));
   if(reflection)$("Metric").add(new Option("VSWR · up to 10:1","swr"));
 }
 const metric=$("Metric").value,points=vna.points,fft=points.map(r=>r.hz);
 const values=points.map(r=>Math.min(metric==="swr"?10:Infinity,r.values[p][metric]));
 const peak=points.reduce((best,r,i)=>(r.values[p].db-points[best].values[p].db)*(reflection?-1:1)>0?i:best,0);
 scale=metric==="phase"?{low:-180,high:180}:metric==="swr"?{low:1,high:10}:
  {low:Math.floor(Math.min(...values)/5)*5-5,high:Math.ceil(Math.max(...values)/5)*5+5};
 frame={lo:fft[0],hi:fft.at(-1),fft,values,peak,unit:metric==="swr"?"VSWR":metric==="phase"?"deg":"dB"};
 text("Trace",["S11","S21","S12","S22"][p]);text("Best",reflection?"Find best match":"Find peak");
 text("Info",points.length+" points · "+vna.z+" Ω");$("Save").disabled=false;
 marker=null;notice();draw();
}
$("Choose").onclick=()=>$("File").click();
$("File").onchange=async()=>{
 const file=$("File").files[0];$("File").value="";
 if(!file)return;
 $("Param").disabled=$("Metric").disabled=$("Best").disabled=true;
 vna=null;clear();text("VDetails","—");text("FileName","");notice("Reading measurement…");
 try{
  if(!/\.s[12]p$/i.test(file.name)||file.size>5e6)throw Error("Choose a .s1p or .s2p file under 5 MB.");
  const data=parseTouchstone(await file.text(),/\.s2p$/i.test(file.name));
  if(!network||!panel.open)return;
  vna=data;
  const names=["S11 · Input reflection","S21 · Forward gain","S12 · Reverse gain","S22 · Output reflection"];
  $("Param").replaceChildren(...names.slice(0,vna.two?4:1).map((s,i)=>new Option(s,i)));
  text("FileName",file.name);$("Param").disabled=$("Metric").disabled=$("Best").disabled=false;
  showFile(true);
 }catch(err){if(network){notice(err.message);if(frame)draw()}}
};
$("Param").onchange=()=>showFile(true);$("Metric").onchange=()=>showFile(false);
$("Best").onclick=()=>{marker=null;draw()};
$("Save").onclick=()=>{
 if(!frame)return;
 let lines;
 if(network){
   lines=["Frequency_Hz,"+["S11","S21","S12","S22"].slice(0,vna.two?4:1).map(k=>k+"_dB,"+k+"_phase_deg").join(","),
    ...vna.points.map(r=>[r.hz,...r.values.flatMap(v=>[v.db,v.phase])].join(","))];
 }else{
   lines=["Frequency_Hz,Level_dBFS,Median_dBFS,Gain_dB,Bin_Hz"+(maxLevels?",Max_hold_dBFS":""),
    ...frame.fft.map((hz,i)=>[hz,frame.values[i],frame.floor,frame.gain,frame.bin,...(maxLevels?[maxLevels[i]]:[])].join(","))];
 }
 const link=document.createElement("a");
 link.href=URL.createObjectURL(new Blob([lines.join("\r\n")],{type:"text/csv"}));
 link.download="Easy-SDR-"+(network?"VNA":"spectrum-"+mhz(frame.centre)+"MHz")+".csv";link.click();
 setTimeout(()=>URL.revokeObjectURL(link.href),3000);
};
function mode(useFile){
 hideMenu();disconnect();clear();network=useFile;$("Picker").hidden=network;$("Radio").hidden=network;$("Network").hidden=!network;
 $("RF").setAttribute("aria-pressed",!network);$("VNA").setAttribute("aria-pressed",network);
 $("MaxLabel").hidden=network||!hold;$("Radio").parentElement.scrollTop=0;
 (network?["Marker · MHz","Magnitude","Phase","VSWR"]:["Peak · MHz","Peak level","Above floor","Noise floor"]).forEach((s,i)=>text("Label"+i,s));
 text("Hint",network?"Tap the curve to move the marker":"Tap the trace or waterfall to measure");
 if(network){
   setStatus("File view");text("Trace","Measurement");
   if(vna)showFile(false);else notice("Open a VNA file to inspect an antenna, cable or filter.");
 }else presets();
}
$("VNA").onclick=()=>{if(!network)mode(true)};
$("RF").onclick=()=>{if(network)mode(false)};
open.onclick=()=>{panel.showModal();syncMonitor();$("Exit").focus();mode(false)};
$("Exit").onclick=()=>panel.close();
panel.addEventListener("close",()=>{endReceiver();syncMonitor()});
window.addEventListener("pagehide",endReceiver);
})();