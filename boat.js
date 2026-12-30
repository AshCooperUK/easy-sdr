"use strict";
(()=>{
 const el=byId,panel=el("boats"),info=panel.querySelector(".pInfo");
 const launch=document.createElement("button");
 launch.id="openBoat";launch.type="button";launch.title="Boat mode";
 launch.setAttribute("aria-label","Boat mode");launch.setAttribute("aria-haspopup","dialog");
 launch.append(panel.querySelector(".pLogo svg").cloneNode(true));
 el("openPlane").before(launch);
 function resize(){
   launch.hidden=el("openPlane").hidden;
   if(launch.hidden&&panel.open)panel.close();
   else if(panel.open)map?.invalidateSize();
 }
 let map,track,home,pin,run=0,selectedId="",following=false,moved=false,watch,refresh,local,online,lastLocal;
 let radio={},remote={},mode="local",localTimer,netTimer,rows=[],lastBox="",credits=[],updated=0;
 const icons=new Map(),buttons=new Map(),paths=new Map();
 const set=(id,value)=>{if(el(id).textContent!==value)el(id).textContent=value};
 const onlineOn=()=>mode!=="local",localOn=()=>mode!=="online";
 const status={starting:"Tuning AIS",live:"Receiving",error:"SDR unavailable",busy:"Waiting for receiver",
   missing:"No receiver",stopped:"Stopped",reserved:"Receiver reserved",offline:"Reconnecting",connecting:"Connecting",
   online:"Online",limit:"Online limit",unavailable:"Feed unavailable",delay:"Updating area"};
 const nav=["Under way","At anchor","Not under command","Restricted manoeuvrability","Constrained by draught","Moored","Aground","Fishing","Under sail",null,null,"Towing astern","Pushing ahead",null,"AIS safety device"];
 const label=a=>a.name||a.call||a.id;
 const group=t=>t>=70&&t<80?"Cargo":t>=80&&t<90?"Tanker":t>=60&&t<70?"Passenger":
   t===30?"Fishing":t===36?"Sailing":t===37?"Pleasure craft":t>=50&&t<60||[31,32,33,34].includes(t)?"Service":"Other";
 const type=t=>({31:"Towing",32:"Long tow",33:"Dredger",34:"Diving support",35:"Military operations",
   50:"Pilot",51:"Search and rescue",52:"Tug",53:"Port tender",54:"Anti-pollution",55:"Law enforcement",
   58:"Medical transport"})[t]||(t>=40&&t<=49?"High-speed craft":!t?"Vessel":group(t));
 const direction=n=>n==null?"—":String(Math.round(n)%360).padStart(3,"0")+"°";
 const knots=n=>n==null?"—":n.toFixed(1);
 const nameSource=a=>a.local?"Local SDR":"Online";
 const age=a=>Math.max(0,Math.floor(Date.now()/1000-a.stamp));
 const elapsed=s=>s<60?s+"s":Math.floor(s/60)+" min";
 const colour=a=>a.local?"var(--mint)":"var(--lilac)";
 const detailsCache=new Map();
 const showPhoto=sdrMap.photoViewer("b",panel,()=>selectedId);
 let photoKey="";
 function updatePhoto(a){
   const key=a?a.id+":"+(a.imo||""):"";
   if(key===photoKey)return;
   photoKey=key;
   showPhoto(a?.id,a?.imo);
 }
 function updateDetails(a){
   info.hidden=!a;
   updatePhoto(a);
   if(!a){track?.setLatLngs([]);return}
   set("bName",label(a));el("bName").style.color=colour(a);
   set("bKind",[type(a.type),nav[a.nav],a.flag].filter(Boolean).join(" · "));
   set("bOrigin",nameSource(a)+" position"+(a.local&&a.channel?" · AIS "+a.channel:"")+(a.both?" · Seen by both":""));
   el("bOrigin").style.color=colour(a);
   set("bSpeed",a.speed==null?"—":knots(a.speed)+" kt");set("bCourse",direction(a.course));
   set("bHeading",direction(a.heading));set("bDist",home?(map.distance(a.pos,home)/1852).toFixed(1)+" NM":"—");
   const grid=info.querySelector(".bData");
   for(const [key,value] of [["MMSI",a.id],["Callsign",a.call],["IMO",a.imo],["Destination",a.dest],
     ["ETA · UTC",a.eta],["Length",a.length&&a.length+" m"],["Beam",a.beam&&a.beam+" m"],["Draught",a.draught&&a.draught+" m"],
     ["Latitude",Math.abs(a.pos[0]).toFixed(5)+"° "+(a.pos[0]<0?"S":"N")],["Longitude",Math.abs(a.pos[1]).toFixed(5)+"° "+(a.pos[1]<0?"W":"E")]]){
     if(!detailsCache.has(key)){
       const dt=document.createElement("dt"),dd=document.createElement("dd");
       dt.textContent=key;grid.append(dt,dd);detailsCache.set(key,[dt,dd]);
     }
     const [dt,dd]=detailsCache.get(key);
     dt.hidden=dd.hidden=!value;
     if(value&&dd.textContent!==String(value))dd.textContent=value;
   }
   set("bAge","Position · "+elapsed(age(a))+" ago");
   set("bFollow",following?"Following":"Follow");el("bFollow").setAttribute("aria-pressed",String(following));
   track.setLatLngs((paths.get(a.id)||[]).map(pt=>pt.pos));
 }
 function centre(a){
   const p=map.latLngToContainerPoint(a.pos),s=map.getSize();
   const shift=s.x>760?167:Math.min(s.x*.29,154);
   map.panBy([p.x-s.x/2-shift,p.y-s.y/2],{animate:false});
 }
 function select(id){
   selectedId=id;following=false;info.scrollTop=0;
   const a=rows.find(r=>r.id===id);
   if(a)centre(a);
   render();
   if(a)buttons.get(id)?.scrollIntoView({block:"nearest"});
 }
 function historyOf(a){
   const h=paths.get(a.id)||[],tail=h.at(-1);
   if(tail&&(a.stamp-tail.t>600||Math.abs(a.pos[1]-tail.pos[1])>180))h.length=0;
   if(!h.length||a.stamp>tail.t&&(a.pos[0]!==tail.pos[0]||a.pos[1]!==tail.pos[1]))h.push({pos:a.pos,t:a.stamp});
   while(h.length>180||h[0]?.t<a.stamp-1800)h.shift();
   paths.set(a.id,h);
 }
 function merge(){
   const merged=new Map();
   for(const stream of [remote,radio])for(const a of stream.vessels||[]){
     if(age(a)>=900)continue;
     const other=merged.get(a.id),local=stream===radio;
     const row={...a,local};
     if(!other){merged.set(a.id,row);continue}
     const best=row.stamp>=other.stamp?row:other;
     const combined={...best,both:true};
     for(const k of ["name","call","type","flag","imo","length","beam","draught","dest","eta"])
       combined[k]??=(best===row?other:row)[k];
     merged.set(a.id,combined);
   }
   rows=Array.from(merged.values());
   for(const key of paths.keys())if(!merged.has(key))paths.delete(key);
   rows.forEach(historyOf);
   if(!moved&&mode==="local"&&rows.length&&map){
     moved=true;fit(rows);
   }
   const chosen=merged.get(selectedId);
   if(following&&chosen)centre(chosen);
   render();
 }
 function visible(){
   const q=el("bQuery").value.toUpperCase().trim(),f=el("bFilter").value;
   return rows.filter(a=>(!f||group(a.type)===f)&&(!q||[a.id,a.call,a.name,a.imo].join(" ").toUpperCase().includes(q)));
 }
 function fit(items){
   const pts=items.map(a=>a.pos);if(home)pts.push(home);
   if(pts.length)map.fitBounds(pts,{maxZoom:10,padding:[52,78],animate:false});
 }
 function marker(a,showName){
   let m=icons.get(a.id);
   if(!m){
     const node=document.createElement("div");
     node.innerHTML='<svg viewBox="0 0 26 26" aria-hidden="true"><path d="M13 1 20 10 20 23 6 23 6 10Z"/><path fill="#102131" stroke="none" d="M8 15h10v3H8z"/></svg><span></span>';
     const icon=L.divIcon({className:"bShip",html:node,iconSize:[32,32],iconAnchor:[16,16]});
     m=L.marker(a.pos,{icon,title:label(a),keyboard:true,riseOnHover:true,bubblingMouseEvents:false});
     m.on("click",()=>select(a.id));icons.set(a.id,m);m.addTo(map);
   }
   const node=m.getElement(),chosen=a.id===selectedId;
   m.setLatLng(a.pos);m.setZIndexOffset(chosen?10000:0);
   node.classList.toggle("local",a.local);node.classList.toggle("chosen",chosen);
   node.classList.toggle("late",age(a)>300);node.title=label(a)+" · "+a.id;
   node.setAttribute("aria-label",node.title);
   node.querySelector("svg").style.transform="rotate("+(a.heading??a.course??0)+"deg)";
   node.classList.toggle("stationary",a.heading==null&&a.course==null);
   const tag=node.querySelector("span");tag.textContent=label(a);tag.hidden=!showName&&!chosen;
 }
 function render(){
   if(!map||!panel.open)return;
   const list=visible().sort((a,b)=>Number(b.local)-Number(a.local)||label(a).localeCompare(label(b)));
   const selected=list.find(a=>a.id===selectedId);
   if(!selected){selectedId="";following=false}
   const bounds=map.getBounds(),mapped=list.filter(a=>bounds.contains(a.pos));
   const ids=new Set(mapped.map(a=>a.id)),all=new Set(list.map(a=>a.id));
   for(const [id,m] of icons)if(!ids.has(id)){m.remove();icons.delete(id)}
   for(const [id,b] of buttons)if(!all.has(id)){b.remove();buttons.delete(id)}
   const used=[];
   for(const a of mapped){
     const {x,y}=map.latLngToContainerPoint(a.pos);
     const w=Math.min(80,8+label(a).length*3.5);
     const show=!used.some(p=>Math.abs(p.y-y)<28&&Math.abs(p.x-x)<p.w+w);
     if(show)used.push({x,y,w});
     marker(a,show);
   }
   list.forEach((a,i)=>{
     let b=buttons.get(a.id);
     if(!b){
       b=document.createElement("button");b.className="pRow";b.type="button";
       b.innerHTML="<span><b></b><small></small></span><span></span><span></span>";
       b.onclick=()=>select(a.id);buttons.set(a.id,b);
     }
     const pos=el("bList").children[i+1];
     if(pos!==b)el("bList").insertBefore(b,pos||null);
     b.setAttribute("aria-pressed",String(a.id===selectedId));b.style.setProperty("--dot",colour(a));
     b.querySelector("b").textContent=label(a);b.title=label(a)+" · "+a.id;
     b.querySelector("small").textContent=type(a.type)+" · "+nameSource(a);
     b.children[1].textContent=direction(a.course);b.children[2].textContent=knots(a.speed);
   });
   set("bCount",String(list.length));set("bMapped",mapped.length+" on map");
   updateDetails(selected);
   el("bEmpty").hidden=!!list.length;
   set("bEmpty",rows.length?"No matching vessels":"No recent vessel positions");
   updateStatus();
 }
 function updateStatus(){
   const live=radio.status==="live",net=remote.status==="online";
   const parts=[];
   if(localOn())parts.push(live?"SDR "+radio.device:status[radio.status]||"Connecting");
   if(onlineOn())parts.push(status[remote.status]||"Connecting");
   set("bState",parts.join(" · "));el("bStatus").classList.toggle("live",live||net);
   set("bMessages",localOn()?(radio.messages||0).toLocaleString()+" AIS messages":"Open Waters AIS");
   set("bHz",onlineOn()&&updated?"Updated "+elapsed(Math.floor((Date.now()-updated)/1000))+" ago":localOn()?"AIS A + B":"Online");
   const radioError={busy:"Receiver in use. Retrying…",stopped:"Stopped in Advanced settings. Reopen this mode to resume.",reserved:"Choose Boat tracking or Automatic in Advanced settings.",missing:"Connect a compatible SDR.",error:"SDR unavailable. Retrying…",offline:"Reconnecting to SDR…"}[radio.status];
   const netError={limit:"Online limit reached. Retrying…",unavailable:"Online feed unavailable. Retrying…"}[remote.status];
   set("bHint",[radioError,netError,lastBox==="limited"&&"Online area limited. Zoom in for full coverage."].filter(Boolean).join(" "));
   el("bWait").hidden=!!rows.length;
   set("bWait",live?"Listening for AIS positions…":net?"No recent vessels here. Move the map to search elsewhere.":radioError||netError||"Connecting…");
 }
 function tick(){
   radioStatus();
   set("bClock",new Date().toISOString().slice(11,19)+" UTC");
   if(local&&Date.now()-lastLocal>10000)local.close();
   if(rows.some(a=>age(a)>=900))merge();
   else if(map){
     const a=rows.find(a=>a.id===selectedId);
     if(a)set("bAge","Position · "+elapsed(age(a))+" ago");
     updateStatus();
   }
 }
 function startLocal(){
   if(!panel.open||!localOn()||local)return;
   const ws=local=sdrMap.endpoint("/boats");lastLocal=Date.now();
   ws.onmessage=e=>{
     if(local!==ws)return;
     lastLocal=Date.now();radio=JSON.parse(e.data);
     if(radio.status==="busy"&&!listening&&!recorder.armed&&!survey)pauseForPlane("Boat mode");
     merge();
   };
   ws.onclose=()=>{
     if(local!==ws)return;
     local=null;radio={status:"offline"};merge();localTimer=setTimeout(startLocal,2600);
   };
 }
 function getBox(){
   const b=map.getBounds(),c=map.getCenter();
   let h=Math.max(.04,b.getNorth()-b.getSouth()),w=Math.max(.04,b.getEast()-b.getWest());
   const factor=Math.min(1,Math.sqrt(98/(w*h)));w*=factor;h*=factor;
   lastBox=factor<1?"limited":"";
   return [Math.max(-85,c.lat-h/2),Math.max(-180,c.lng-w/2),Math.min(85,c.lat+h/2),Math.min(180,c.lng+w/2)]
     .map(v=>Math.round(v*100)/100);
 }
 function schedule(ms){
   clearTimeout(netTimer);
   if(onlineOn()&&panel.open)netTimer=setTimeout(request,ms);
 }
 function request(){
   if(!panel.open||!map||!onlineOn())return;
   if(online||document.hidden){schedule(1500);return}
   const box=getBox(),ws=online=sdrMap.endpoint("/boats-online");
   const timeout=setTimeout(()=>ws.close(),11000);
   ws.onopen=()=>{if(online===ws)ws.send(JSON.stringify(box))};
   function done(data){
     clearTimeout(timeout);
     if(online!==ws)return;
     online=null;ws.close();
     if(data.status==="online"){
       updated=Date.now();remote=data;
       credits=data.credits||[];
       set("bSources","Reports up to 15 minutes old. Coverage depends on nearby stations.\n"+credits.join("\n"));
     }else remote={...remote,status:data.status};
     merge();
     const movedAway=box.some((v,i)=>Math.abs(getBox()[i]-v)>.03);
     schedule(data.retry?1000*data.retry:movedAway?950:20000);
   }
   ws.onmessage=e=>done(JSON.parse(e.data));ws.onclose=()=>done({status:"unavailable"});
 }
 function disconnect(){
   clearTimeout(netTimer);clearTimeout(localTimer);clearTimeout(refresh);
   const previous=[online,local];online=local=null;previous.forEach(ws=>ws?.close());
   radio={};remote={};updated=0;lastBox="";paths.clear();rows=[];
 }
 function start(){
   disconnect();following=false;selectedId="";
   el("bMode").value=mode;el("bCredit").hidden=el("bProvider").hidden=!onlineOn();
   set("bSources","The map area is sent to Open Waters when online. Reports expire after 15 minutes.");
   set("bSubtitle",mode==="local"?"161.975 + 162.025 MHz":mode==="both"?"AIS + Open Waters":"Open Waters AIS");
   if(!localOn())resumeFromPlane();
   if(!map)return;
   render();startLocal();schedule(10);
 }
 // The map borrows this tab's normal radio. It never reserves an IPTV or recording receiver.
 const band=el("bBand"),listen=el("bListen"),squelchSlider=el("bSquelch"),loudness=el("bVolume");
 let listening=null,hz=0,peak=0,lastFrame=0,hang=0,level=6,choices,spare=false;
 function marineChannels(groups){
   const known=new Set(),items=[];
   for(const g of groups.slice().sort((a,b)=>Number(/marine/i.test(b.name))-Number(/marine/i.test(a.name)))){
     for(const c of g.channels){
       if(!c||c.mode!=="NFM"||known.has(c.hz))continue;
       const f=c.hz;
       if(!((f>=156000000&&f<=157450000)||f===157850000||(f>=160600000&&f<=162050000)))continue;
       if([156525000,161975000,162025000].includes(f))continue;
       known.add(f);items.push({group:g.name,hz:f,name:c.name});
     }
   }
   return items;
 }
 function marineMenu(){
   choices=library;
   let wanted=band.value;
   if(!wanted)try{wanted=localStorage.getItem("marineChannel")}catch{}
   band.replaceChildren();
   let group;
   for(const c of marineChannels(library)){
     if(!group||group.label!==c.group){
       group=document.createElement("optgroup");group.label=c.group;band.append(group);
     }
     const mhz=(c.hz/1e6).toFixed(6).replace(/0{1,3}$/,"");
     group.append(new Option((c.name?c.name+" · ":"")+mhz+" MHz",c.hz));
   }
   const options=Array.from(band.options);
   const option=options.find(o=>o.value===wanted)||options.find(o=>o.value==="156800000")||options[0];
   if(option)option.selected=true;
   band.disabled=!option;band.title=option?.text||"No marine presets";
 }
 function resetSignal(){peak=lastFrame=hang=0}
 function setLevel(){
   level=squelchSlider.valueAsNumber;
   const value=level?level+" dB":"Open";
   set("bLevel",value);squelchSlider.setAttribute("aria-valuetext",value);resetSignal();
 }
 function passMarine(f,strength){
   if(!listening||f!==hz)return false;
   const now=performance.now();
   peak=Math.max(peak,strength);lastFrame=now;
   if(strength>=level*2)hang=now+240;
   return !level||now<hang;
 }
 function needsOnline(){
   return localOn()&&!(radio.status==="live"&&((powered&&connected&&!tvPaused&&!planeSuspended)||spare));
 }
 function radioStatus(){
   if(choices!==library&&!listening)marineMenu();
   const blocked=recorder.armed||scanning||survey;
   const switchSource=needsOnline();
   listen.disabled=!listening&&(!map||!band.value||!!blocked);
   listen.setAttribute("aria-pressed",String(!!listening));
   set("bListen",listening?"Stop":switchSource?"Online + listen":"Listen");
   const note=listening?(listening.switched?"Online map while listening · Stop restores AIS":""):
     blocked?"Stop scanning or recording first.":!band.value?"Add a marine NFM preset first.":
     switchSource?"Uses Open Waters for the map while listening.":"";
   set("bRadioNote",note);
   const now=performance.now(),open=!!listening&&(!level||peak>=level*2||now<hang);
   const state=!listening?"NFM":!connected||tvPaused||!lastFrame||now-lastFrame>1500?"Waiting for SDR":
     audioFailed||audio?.state!=="running"?"Tap volume for audio":muted||!volume.valueAsNumber?"Muted":
     ((!level?"Open":open?"Receiving":"Monitoring")+" · "+peak/2+" dB");
   set("bRadioState",state);el("bRadioState").classList.toggle("live",open);peak=0;
 }
 function initRadio(token){
   spare=false;
   loudness.value=volume.value;
   try{
     const saved=localStorage.getItem("marineSquelch");
     if(saved!==null&&/^(?:[0-9]|[12][0-9]|30)$/.test(saved))squelchSlider.value=saved;
   }catch{}
   setLevel();marineMenu();radioStatus();
   const ws=sdrMap.endpoint("/receivers");
   const timeout=setTimeout(()=>ws.close(),6000);
   ws.onclose=()=>clearTimeout(timeout);
   ws.onopen=()=>ws.send("status");
   ws.onmessage=e=>{
     ws.close();
     if(token!==run||!panel.open)return;
     const devices=(JSON.parse(e.data).receivers||[]).filter(r=>["web","radio","both"].includes(r.role));
     spare=devices.length>1&&devices.some(d=>d.activity==="Idle");
     radioStatus();
   };
 }
 function retuneMarine(){
   if(!band.value)return;
   band.title=band.selectedOptions[0].text;
   try{localStorage.setItem("marineChannel",band.value)}catch{}
   if(!listening)return;
   hz=Number(band.value);resetSignal();marineGate=passMarine;requestAudio();
   tuneDirect(hz,"NFM");radioStatus();
 }
 function endMarine(){
   if(!listening)return;
   const prior=listening;listening=null;
   marineGate=null;resetSignal();requestAudio();
   if(!prior.powered)setPower(false);
   const index=library.findIndex(g=>g.name===prior.group);
   const g=library[index];
   if(!prior.manual&&g?.channels[prior.n-1]?.hz===prior.hz){
     g.selected=prior.n;g.favOnly=prior.favourites;
     replaceLibrary(library,index);
     if(prior.override){
       bank={...g,channels:g.channels.slice()};
       bank.channels[prior.n-1]=prior.channel;modeOverride=true;
       buildPlans();tune(prior.n,true);
     }
   }else tuneDirect(prior.hz,prior.channel.mode,Math.max(0,index));
   muted=prior.muted;volume.value=prior.volume;updateVolume();
   mode=prior.source;el("bMode").value=mode;el("bMode").disabled=false;
   if(panel.open&&prior.switched){
     if(mode==="local")start();
     else{set("bSubtitle","AIS + Open Waters");startLocal()}
   }
   radioStatus();
 }
 band.onchange=retuneMarine;
 loudness.oninput=()=>{
   if(listening){muted=false;volume.value=loudness.value;updateVolume();enableAudio()}
 };
 squelchSlider.oninput=()=>{
   setLevel();
   try{localStorage.setItem("marineSquelch",squelchSlider.value)}catch{}
   if(listening){enableAudio();radioStatus()}
 };
 listen.onclick=()=>{
   if(listening){endMarine();return}
   if(!band.value||recorder.armed||scanning||survey)return;
   const channel=bank.channels[selected-1];
   listening={source:mode,switched:needsOnline(),muted,volume:volume.value,powered,
     group:library[bankIndex].name,n:selected,manual,override:modeOverride,channel,hz:channel.hz,favourites:onlyFavourites};
   el("bMode").disabled=true;
   if(listening.switched){
     mode="online";el("bMode").value=mode;
     clearTimeout(localTimer);const old=local;local=null;old?.close();radio={};
     el("bCredit").hidden=el("bProvider").hidden=false;
     set("bSubtitle","Open Waters AIS");merge();schedule(10);
   }
   retuneMarine();
   if(listening.switched)resumeFromPlane();
   if(!powered)setPower(true);
   muted=false;volume.value=loudness.value;updateVolume();enableAudio();radioStatus();
 };

 const tools=panel.querySelector(".pTools");
 for(const key of ["Home","Fit","Plus","Minus"]){
   const b=el("p"+key).cloneNode(true);b.id="b"+key;
   if(key==="Fit"){b.title="Fit vessels";b.setAttribute("aria-label",b.title)}
   tools.append(b);
 }
 el("bHome").onclick=()=>{if(home){moved=true;following=false;map.setView(home,8)}};
 el("bFit").onclick=()=>{select("");fit(visible())};
 el("bPlus").onclick=()=>map.zoomIn();el("bMinus").onclick=()=>map.zoomOut();
 el("bQuery").oninput=render;el("bFilter").onchange=render;
 el("bFollow").onclick=()=>{
   const a=rows.find(a=>a.id===selectedId);
   if(!a)return;
   following=!following;if(following)centre(a);updateDetails(a);
 };
 el("bDeselect").onclick=()=>select("");
 el("bMode").onchange=()=>{
   mode=el("bMode").value;
   try{localStorage.setItem("easy-sdr-boat-source",mode)}catch{}
   start();
 };
 el("bExit").onclick=()=>panel.close();
 launch.onclick=async()=>{
   if(panel.open||launch.hidden||survey)return;
   const token=++run;
   try{mode=localStorage.getItem("easy-sdr-boat-source")}catch{}
   if(!["local","both","online"].includes(mode))mode="local";
   panel.showModal();initRadio(token);el("bExit").focus();el("bMode").value=mode;
   el("bFilter").value="";el("bQuery").value="";el("bCredit").open=false;
   el("bHome").hidden=true;info.hidden=true;moved=false;set("bState","Loading map");
   el("bWait").hidden=false;set("bWait","Loading map…");
   try{
     const [geo,station]=await Promise.all([sdrMap.loadMap(),sdrMap.ask("/station",{action:"get"})]);
     if(!panel.open||token!==run)return;
     if(!map){
       ({map,track}=sdrMap.createMap("bMap",geo,false));
       map.on("dragstart",()=>{moved=true;following=false});
       map.on("moveend resize",()=>{
         if(!panel.open)return;
         clearTimeout(refresh);refresh=setTimeout(render,60);if(!following)schedule(800);
       });
     }
     home=station?.pos||null;pin?.remove();pin=null;
     map.invalidateSize();map.setView(home||[52.75,1.9],home?8:7,{animate:false});
     if(home){
       el("bHome").hidden=false;
       pin=L.circleMarker(home,{radius:7,color:"#83d7ff",fillColor:"#163747",weight:2,fillOpacity:1})
         .bindTooltip("Receiver").addTo(map);
     }
     start();tick();watch=setInterval(tick,1000);
   }catch(err){set("bState","Map unavailable");set("bWait","Close and reopen Boat mode to retry.");console.error(err)}
 };
 panel.addEventListener("close",()=>{
   ++run;endMarine();disconnect();clearInterval(watch);resumeFromPlane();
   for(const m of icons.values())m.remove();icons.clear();
   for(const b of buttons.values())b.remove();buttons.clear();
   track?.setLatLngs([]);selectedId="";following=false;updatePhoto(null);
 });
 window.addEventListener("pagehide",()=>{if(panel.open)panel.close()});
 window.addEventListener("resize",resize);resize();
})();
