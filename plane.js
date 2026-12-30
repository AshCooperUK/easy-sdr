"use strict";
(()=>{
 const el=byId, panel=el("planes"), info=panel.querySelector(".pInfo"), list=el("pList");
 const jet='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 1c1 0 1.8 1.2 1.8 3v5l8.6 5.4V17l-8.6-2.7v5l3 2V23L12 22l-4.8 1v-1.7l3-2v-5L1.6 17v-2.6L10.2 9V4c0-1.8.8-3 1.8-3Z"/></svg>';
 const launch=document.createElement("button");
 launch.id="openPlane";launch.title="Plane mode";launch.setAttribute("aria-label",launch.title);
 launch.setAttribute("aria-haspopup","dialog");launch.innerHTML=jet;
 panel.querySelector(".pLogo").innerHTML=jet;
 el("openDrive").before(launch);
 const screenOK=matchMedia("(min-width:768px) and (min-height:550px)");
 const phone=navigator.userAgentData?.mobile===true||/iPhone|iPod|Android.*Mobile|Windows Phone/i.test(navigator.userAgent);
 function resize(){
   launch.hidden=phone||!screenOK.matches||(navigator.maxTouchPoints>0 && Math.min(screen.width,screen.height)<600);
   el("pSettings").hidden=el("pLocation").hidden=launch.hidden;
   if(launch.hidden && panel.open)panel.close();
   else if(panel.open&&map)map.invalidateSize();
 }
 let map,geo,loading,link,reconnect,watch,last,attempt=0,active=null,following=false,auto=true,track,labels;
 let rows=[],status="",traffic="both";
 const trafficKeys=el("pTraffic").querySelectorAll("button");
 function included(a){
   return traffic==="both"||a.mil===(traffic==="military");
 }
 function matches(a,query){
   return included(a)&&(!query||(a.flight+" "+a.id+" "+origin(a).toUpperCase()).includes(query));
 }
 function setTraffic(value){
   traffic=value;limit=100;list.scrollTop=0;paintKey="";
   for(const key of trafficKeys)key.setAttribute("aria-pressed",String(key.value===value));
 }
 for(const key of trafficKeys)key.onclick=()=>{setTraffic(key.value);render()};
 const icons=new Map(),buttons=new Map(),paths=new Map();
 const pref="easy-sdr-plane-source", areaKey="easy-sdr-plane-area";
 let mode="local",online=false,net,netTimer,netLast,localData,netData,area=[52.7,1.2],stamp=0;
 try{
   mode=localStorage.getItem(pref);if(!["local","both","online"].includes(mode))mode="local";online=mode!=="local";
   const a=JSON.parse(localStorage.getItem(areaKey));
   if(Array.isArray(a)&&a.length===2&&a.every(Number.isFinite)&&Math.abs(a[0])<=85&&Math.abs(a[1])<=180)area=a;
 }catch{}
 function setSource(value){
   mode=value;online=value!=="local";
   try{localStorage.setItem(pref,value)}catch{}
   el("pMode").value=value;
 }
 let globalView=false;
 const endpoint=path=>new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+path);
 function ask(path,q){
   return new Promise(resolve=>{
     const s=endpoint(path),timer=setTimeout(()=>finish(null),22000);
     function finish(reply){clearTimeout(timer);resolve(reply?.error?null:reply);s.close()}
     s.onopen=()=>s.send(JSON.stringify(q));
     s.onmessage=e=>finish(JSON.parse(e.data));s.onclose=()=>finish(null);
   });
 }
 let home=null,pin,routeLayer,points=[],bioKey="",useLookup=true,homeSeq=0;
 try{useLookup=localStorage.getItem("air-lookup")!=="off"}catch{}
 async function locate(action="get",centre=false){
   const seq=++homeSeq;
   el("pSet").disabled=el("pClear").disabled=true;
   const r=await ask("/station",{action,postcode:action==="set"?el("pPost").value:"",airband:true});
   if(seq!==homeSeq)return;
   el("pSet").disabled=el("pClear").disabled=false;
   if(!r){text("pNote",action==="set"?"Check the postcode or try again.":"Receiver location unavailable");return}
   home=r.pos;pin?.remove();pin=null;
   airportsNear=r.nearby||[];
   if(panel.open)airMenu();
   if(action!=="get")el("pPost").value="";el("pClear").hidden=el("pHome").hidden=!home;
   text("pNote",home?"Receiver saved · "+home.map(x=>x.toFixed(3)+"°").join(", ")+(r.nearby?" · "+airportsNear.length+" airports within 50 NM":" · Airport list unavailable"):"Set a UK postcode for nearby airband channels · Postcodes.io");
   if(home&&map&&panel.open){
     pin=L.marker(home,{title:"Receiver · postcode centre",icon:L.divIcon({className:"pHome",iconSize:[28,28],
       html:'<svg viewBox="0 0 24 24"><path d="M4 11 12 4 20 11V20H4Z"/></svg>'})}).addTo(map);
     if(centre&&auto)map.setView(home,7,{animate:false});
   }
 }
 el("pSet").onclick=()=>locate("set");el("pClear").onclick=()=>locate("remove");
 el("pPost").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();locate("set")}};
 el("pHome").onclick=()=>{following=auto=false;map.setView(home,8)};
 window.planeSource={edit(){el("pSource").value=mode;el("pLookup").value=useLookup?"on":"off";locate()},
   save(){setSource(el("pSource").value);useLookup=el("pLookup").value==="on";
     try{localStorage.setItem("air-lookup",el("pLookup").value)}catch{}}};
 let report={};
 function chooseSector(a,d){
   if(!a.pos)return;
   let best=Infinity,pick;
   for(const r of d.routes||[]){
     const [p,q]=r.ports.map(v=>v.slice(2,4));
     if(![...p,...q].every(Number.isFinite))continue;
     const len=map.distance(p,q),from=map.distance(p,a.pos),to=map.distance(a.pos,q);
     const extra=(from+to-len)/1852;
     if(!len||extra>Math.max(65,len/1852*.16))continue;
     const score=extra+((a.alt==="ground")?Math.min(from,to)/1852:0);
     if(score<best){best=score;pick=r}
   }
   if(!pick)return;
   text("pPorts",pick.ports.map(([iata,city,,,icao,name,country,elevation],i)=>
     (i?"To":"From")+" · "+iata+" / "+icao+" · "+country+"\n"+(name||city)+(elevation?" · "+elevation+" ft":"")).join("\n")+"\nReported by "+pick.source+" · indicative path");
   route(pick.ports);
 }
 function arc([y,x],[lat,lon]){
   const rad=Math.PI/180,vec=(a,b)=>[Math.cos(a*rad)*Math.cos(b*rad),Math.cos(a*rad)*Math.sin(b*rad),Math.sin(a*rad)];
   const u=vec(y,x),v=vec(lat,lon),out=[[]];
   for(let i=0;i<=100;i++){
     const [a,b,c]=u.map((n,k)=>n*(100-i)+v[k]*i);
     const point=[Math.atan2(c,Math.hypot(a,b))/rad,Math.atan2(b,a)/rad];
     if(Math.abs((out.at(-1).at(-1)?.[1]??point[1])-point[1])>180)out.push([]);
     out.at(-1).push(point);
   }
   return out;
 }
 let registry={},lastFacts="";
 function regCountry(reg){
   if(!reg||!geo?.marks)return "";
   const key=reg.toUpperCase().trim();
   if(/^N[0-9]/.test(key))return geo.marks.N;
   if(/^JA[0-9]/.test(key))return geo.marks.JA;
   if(!key.includes("-"))return "";
   const prefix=key.split("-")[0];
   return geo.marks[key.slice(0,4)]||geo.marks[prefix]||"";
 }
 function airRegion(a){
   if(!a.pos||a.geometric||!(a.age<=180)||!(Number.isFinite(a.alt)||a.alt==="ground"))return "";
   const [y,x]=a.pos,fl=a.alt==="ground"?0:Math.max(0,a.alt/100);
   function inside(ring){
     let within=false;
     for(let i=0,j=ring.length-1;i<ring.length;j=i++){
       const [xi,yi]=ring[i],[xj,yj]=ring[j];
       if((yi>y)!==(yj>y)&&x<(xj-xi)*(y-yi)/(yj-yi)+xi)within=!within;
     }
     return within;
   }
   for(const [west,south,east,north,lo,hi,id,name,rings] of geo?.regions||[]){
     if(x<west||x>east||y<south||y>north||fl<lo||hi!=null&&fl>=hi)continue;
     if(inside(rings[0])&&!rings.slice(1).some(inside))return [name,id].filter(Boolean).join(" · ");
   }
   return "";
 }
 function telemetry(a,d){
   const current=a.reg||d.reg;
   // A reassigned address or changed registration must never inherit an old serial.
   const archive=(!current||current===registry.reg)&&(!a.type||!registry.code||a.type===registry.code)?registry:{};
   const reg=current||archive.reg;
   const angle=v=>v==null?"":String(Math.round(v)%360).padStart(3,"0")+"°";
   const unit=(n,s)=>n==null?"":fmt(n,s);
   const location=a.pos?a.pos.map((v,i)=>Math.abs(v).toFixed(5)+"° "+(i?v<0?"W":"E":v<0?"S":"N")):[];
   const category={A1:"Light",A2:"Small",A3:"Large",A4:"High wake vortex",A5:"Heavy",A6:"High performance",A7:"Rotorcraft",B1:"Glider",B2:"Lighter than air",B3:"Parachutist",B4:"Ultralight",B6:"Uncrewed",B7:"Space vehicle"}[a.category];
   const groups=[
     ["Aircraft",[
       ["Registration",reg],["Country / territory",regCountry(reg)],["Serial (MSN)",archive.serial],
       ["Age (approx.)",archive.year?Math.max(0,new Date().getUTCFullYear()-archive.year)+" yr · "+archive.year:""],
       ["Type code",a.type||archive.code],["Emitter category",category],
       ["Engines",archive.engines],["Flight number",d.number!==a.flight&&d.number],
       ["Operator country",d.country],["Radio name",d.radio]]],
     ["Speed & altitude",[
       ["Barometric",a.alt==="ground"?"Ground":a.geometric?"":unit(a.alt," ft")],
       ["Geometric (GNSS)",unit(a.alt_geom," ft")],["Vertical speed",unit(a.climb," ft/min")],
       ["Geometric rate",a.geom_rate!==a.climb&&unit(a.geom_rate," ft/min")],
       ["True airspeed",unit(a.tas," kt")],["Indicated airspeed",unit(a.ias," kt")],
       ["Mach",a.mach?.toFixed(3)],["True heading",angle(a.true_heading)],["Magnetic heading",angle(a.mag_heading)],
       ["Bank angle",a.roll!=null&&a.roll.toFixed(1)+"°"],["Selected altitude",unit(a.nav_altitude_mcp??a.nav_altitude_fms," ft")],
       ["Selected heading",angle(a.nav_heading)],["Pressure setting",a.nav_qnh!=null&&a.nav_qnh.toFixed(1)+" hPa"]]],
     ["Conditions · estimated",[
       ["Wind",[angle(a.wd),unit(a.ws," kt")].filter(Boolean).join(" · ")],
       ["Outside air",unit(a.oat," °C")],["Total air",unit(a.tat," °C")]]],
     ["Position & signal",[
       ["Source",[origin(a),a.source].filter(Boolean).join(" · ")],
       [a.id.startsWith("~")?"Address":"ICAO 24-bit",a.id],["Squawk",a.squawk],
       ["Signal",a.rssi!=null&&a.rssi.toFixed(1)+" dBFS"],["Latitude",location[0]],["Longitude",location[1]],
       ["FIR / UIR (approx.)",airRegion(a)],["Last fix",a.pos&&a.age<=180&&new Date(Date.now()-a.age*1000).toISOString().slice(11,19)+" UTC"]]]
   ];
   const folded=groups.map(([title,pairs])=>[title,pairs.filter(([,value])=>value)]).filter(([,pairs])=>pairs.length);
   const key=JSON.stringify(folded);
   if(key===lastFacts)return;
   lastFacts=key;
   const frag=document.createDocumentFragment();
   for(const [title,pairs] of folded){
     const head=document.createElement("h4"),grid=document.createElement("dl");
     head.textContent=title;frag.append(head,grid);
     for(const [label,v] of pairs){
       const term=document.createElement("dt"),value=document.createElement("dd");
       term.textContent=label;value.textContent=v;grid.append(term,value);
     }
   }
   el("pFacts").replaceChildren(frag);
   el("pArchive").hidden=!archive.reg;
   el("pRecent").hidden=!reg;
   if(reg)el("pRecent").href="https://www.flightaware.com/live/flight/"+encodeURIComponent(reg.replace(/-/g,""));
 }
 function flightFacts(a){
   const d=report,live=a.pos&&a.age<=180;
   el("pTrip").hidden=!points.length||!live;
   if(!el("pTrip").hidden){
     const from=map.distance(a.pos,points[0])/1852,to=map.distance(a.pos,points[1])/1852;
     const pct=Math.round(100*from/Math.max(1,from+to));
     el("pBar").value=pct;
     const eta=a.speed>100&&a.alt!=="ground"?new Date(Date.now()+3600000*to/a.speed).toISOString().slice(11,16):null;
     text("pProgress","≈ "+pct+"% · "+fmt(to," NM left")+(eta?" · Est. "+eta+" UTC":""));
     el("pTrip").title="Straight-line estimate at current ground speed. Excludes weather, diversions and approach time.";
   }
   if(!el("pExpanded").open)return;
   telemetry(a,d);
   const h=paths.get(a.id)||[],chart=el("pChart");
   chart.hidden=h.length<2;
   if(chart.hidden){text("pHist","Waiting for track history");return}
   const g=chart.getContext("2d");g.clearRect(0,0,540,118);
   const dt=Math.max(1,h.at(-1).t-h[0].t);
   const caption=[];
   for(const [field,color,label] of [["alt","#71f2d1","Altitude (ft)"],["speed","#ffc477","Speed (kt)"]]){
     const data=h.filter(p=>Number.isFinite(p[field]));
     if(data.length<2)continue;
     const low=Math.min(...data.map(p=>p[field])),high=Math.max(...data.map(p=>p[field]));
     caption.push(label+" "+fmt(low)+"–"+fmt(high));
     g.lineWidth=3;g.strokeStyle=color;g.beginPath();
     for(const p of data)g.lineTo(6+(p.t-h[0].t)*528/dt,high===low?(field==="alt"?40:80):110-(p[field]-low)*100/(high-low));
     g.stroke();
   }
   text("pHist","Last "+Math.round(dt/1000)+"s · "+caption.join(" · "));
 }
 el("pExpanded").ontoggle=()=>{if(active)details()};


 function route(route){
   routeLayer?.remove();points=[];el("pShow").hidden=true;
   if(!route?.length)return;
   text("pRoute","Reported · "+route.map(([iata,city])=>[iata,city].filter(Boolean).join(" ")).join(" → "));
   if(!route.every(r=>r.length>=4&&r.slice(2,4).every(Number.isFinite)))return;
   points=route.map(r=>r.slice(2,4));
   routeLayer=L.layerGroup().addTo(map);
   const parts=arc(...points);
   L.polyline(parts,{dashArray:"6 7",color:"#a0d6fa",weight:1.7,opacity:.8,interactive:false}).addTo(routeLayer);
   points.forEach((p,i)=>{
     const label=document.createElement("span");label.textContent=(i?"To ":"From ")+route[i][0];
     L.circleMarker(p,{radius:5,color:"#bcddff",fillColor:"#142f43",fillOpacity:1,weight:2})
       .bindTooltip(label,{permanent:true,direction:"bottom",offset:[0,7]}).addTo(routeLayer);
   });
   track.bringToFront();el("pShow").hidden=false;
 }
 el("pShow").onclick=()=>{
   const a=rows.find(v=>v.id===active);
   if(!points.length)return;
   following=auto=false;
   map.fitBounds(a?.pos?[...points,a.pos]:points,{paddingTopLeft:[map.getSize().x>750?370:50,60],paddingBottomRight:[80,90],maxZoom:9,animate:false});
 };
 function photoViewer(prefix,dialog,selected){
 let photoVersion=0,photoTimer;
 const vessel=prefix==="b";
 return function showPhoto(id,imo){
   const version=++photoVersion,header=el(prefix+"Portrait"),credit=el(prefix+"Photo");
   clearTimeout(photoTimer);
   credit.hidden=true;
   credit.querySelector("img")?.remove();
   credit.removeAttribute("href");
   header.classList.remove("hasPhoto");
   if(!useLookup||!id||!(vessel?/^[2-7][0-9]{8}$/:/^[A-F0-9]{6}$/).test(id))return;
   // Coalesce quick mouse/touch selection changes. Never display a previous photo.
   photoTimer=setTimeout(async()=>{
     const valid=()=>version===photoVersion&&dialog.open&&selected()===id&&useLookup;
     if(!valid())return;
     const photo=await ask(vessel?"/vessel-photo":"/flight-info",vessel?{id,imo}:{id,photo:true}).catch(()=>null);
     if(!valid()||!photo?.image)return;
     const img=new Image();
     img.alt="";img.referrerPolicy="no-referrer";
     img.src=photo.image;
     try{await img.decode()}catch{return}
     if(!valid())return;
     credit.href=photo.link;credit.prepend(img);
     text(prefix+"CreditLine",vessel?photo.credit:"© "+photo.author+" · Airport-Data");
     credit.title=vessel?"Open vessel photograph · Cropped and shaded for display":"View aircraft photo on Airport-Data.com";
     credit.hidden=false;header.classList.add("hasPhoto");
   },180);
 };
 }
 const showPhoto=photoViewer('p',panel,()=>active);
 async function biography(a){
   const call=(a.flight||"").replace(/[^A-Z0-9]/g,""),key=a.id+":"+call;
   text("pDist",a.pos&&home?fmt(map.distance(home,a.pos)/1852," NM from receiver"):"");
   if(key===bioKey){if(!points.length&&report.routes)chooseSector(a,report);flightFacts(a);return}
   if(!bioKey.startsWith(a.id+":")){info.scrollTop=0;showPhoto(a.id)}
   bioKey=key;route();report={};registry={};text("pPorts","");flightFacts(a);
   el("pExternal").hidden=!call;
   el("pExternal").href="https://www.flightaware.com/live/flight/"+encodeURIComponent(call);
   el("pBrand").hidden=true;
   const kind=(a.mil?"Military · ":"")+shapes[shape(a)][2];
   text("pCarrier",kind);text("pModel",[a.type,a.reg].filter(Boolean).join(" · ")||"Type unavailable");
   text("pRoute","Route unavailable");
   if(a.id.startsWith("~"))return;
   ask("/flight-info",{id:a.id,local:true}).then(record=>{
     if(bioKey!==key||!record)return;
     registry=record;
     const latest=rows.find(r=>r.id===a.id);
     if(latest)flightFacts(latest);
   });
   if(!useLookup)return;
   text("pRoute","Looking up route…");
   const d=await ask("/flight-info",{id:a.id,call});
   if(bioKey!==key)return;
   text("pRoute","Route unavailable");
   if(!d)return;
   text("pCarrier",d.airline?(a.mil?"Military · ":"")+d.airline:kind);
   text("pModel",[d.model||a.type||"Type unavailable",d.reg||a.reg].filter(Boolean).join(" · "));
   if(d.logo){el("pBrand").src="data:image/png;base64,"+d.logo;el("pBrand").hidden=false}
   report=d;
   const latest=rows.find(r=>r.id===a.id)||a;
   displayCall(latest,d);chooseSector(latest,d);flightFacts(latest);
 }
 const shapes={
   unknown:["M12 1L15 10L22 17L13 14L12 21L11 14L2 17L9 10Z",20,"Aircraft"],
   light:["M12 1Q14 1 14 7L23 8V12L14 11L13 18L17 19V21H7V19L11 18L10 11L1 12V8L10 7Q10 1 12 1Z",21,"Light aircraft"],
   medium:[jet.split('d="')[1].split('"')[0],26,"Medium aircraft"],
   heavy:["M12 0Q14 0 14 6V8L16 9V6H18V10L20 11V9H22V12L24 13V16L14 13L13.5 19L18 22V24L12 22L6 24V22L10.5 19L10 13L0 16V13L2 12V9H4V11L6 10V6H8V9L10 8V6Q10 0 12 0Z",32,"Heavy aircraft"],
   rotor:["M11 3H13V9Q17 10 15 15L13 16V20H16V22H8V20H11V16Q7 14 9 10L11 9ZM3 1L12 9L21 1L23 3L14 11L23 19L21 21L12 13L3 21L1 19L10 11L1 3Z",25,"Helicopter"],
   fast:["M12 0L15 9L23 17V19L15 16L18 23L12 21L6 23L9 16L1 19V17L9 9Z",26,"Fast jet"],
   glider:["M12 2L13 9L24 10V12L13 11L12.6 19L16 20V21H8V20L11.4 19L11 11L0 12V10L11 9Z",23,"Glider"]
 };
 function shape(a){
   const t=a.type||"";
   if(a.category==="A7"||/^(H(60|64|47|53)|EC[0-9]|R22|R44|R66|A10[9]|A139|S76|S92|B06|B4[02]|AS[35]|EH10|BELL|MD5|H1[46])/.test(t))return "rotor";
   if(a.category==="B1"||t==="GLID")return "glider";
   if(a.category==="A6"||/^(EUFI|TOR|F1[4568]|F22|F35|HAWK|RFAL|GRIF|T38)/.test(t))return "fast";
   if(a.category==="A5"||/^(A3[03458]|A40M|B7[4678]|B70|C17|C5M|K35|DC10|MD11|IL76|AN12|A124)/.test(t))return "heavy";
   if(a.category==="A1"||/^(C1|C2[01]|PA|DA[24]|P28|SR2|BE[235]|DR4|ULAC|PC12|P68|TBM|RV|G11)/.test(t))return "light";
   return t||/^A[234]$/.test(a.category)?"medium":"unknown";
 }
 const vector={};let layer,dots=[],mapFrame,limit=100,held=null;
 const used=new Set();
 function space(x,y){
   x=Math.floor(x/38);y=Math.floor(y/11);
   const k=y*10000+x;if(used.has(k))return false;
   for(let i=-1;i<=1;i++)for(let j=-1;j<=1;j++)used.add(k+i*10000+j);
   return true;
 }
 let paintKey="";
 el("pSpace").onchange=()=>{paintKey="";render()};
 function dense(all){
   const key=all.length?[stamp,map.getZoom(),map.getCenter().toString(7),map.getSize().toString(),active,heard,el("pQuery").value,all.length].join("/"):"";
   if(key&&key===paintKey)return;
   paintKey=key;
   dots=[];
   if(!layer&&all.length){layer=L.DomUtil.create("canvas","pDense",map.getContainer());layer.style.cssText="position:absolute;inset:0;pointer-events:none;z-index:405";}
   if(!layer)return;
   if(!all.length){layer.hidden=true;return}
   layer.hidden=false;
   const sz=map.getSize(),d=Math.min(devicePixelRatio,2),size=Math.min(19,Math.max(6,2.6*map.getZoom()-1));
   layer.width=sz.x*d;layer.height=sz.y*d;layer.style.width=sz.x+"px";layer.style.height=sz.y+"px";
   const c=layer.getContext("2d");
   for(const a of all){
     const p=map.latLngToContainerPoint(a.pos),k=shape(a),s=d*size*shapes[k][1]/624;
     dots.push([p,a.id,flight(a),a.mil]);
     c.setTransform(s,0,0,s,p.x*d,p.y*d);c.rotate((a.track||0)*Math.PI/180);c.translate(-12,-12);
     c.fillStyle=a.mil?"#ff8270":"#b49aff";c.fill(vector[k]??=new Path2D(shapes[k][0]));
   }
   c.setTransform(d,0,0,d,0,0);c.textAlign="center";c.textBaseline="middle";
   c.font="bold "+(map.getZoom()<5?9:11)+"px system-ui";
   c.lineWidth=2.5;c.lineJoin="round";c.strokeStyle="#0a1726";c.fillStyle="#f0edff";
   const spaced=el("pSpace").checked;
   for(const [p,,label,military] of dots){
     const x=Math.min(sz.x-28,Math.max(28,p.x)),y=p.y>sz.y-60?p.y-size/2-8:p.y+size/2+8;
     if(spaced&&!space(x,y))continue;
     c.fillStyle=military?"#ff9988":"#f0edff";
     c.strokeText(label,x,y);c.fillText(label,x,y);
   }
 }
 function hit(e){
   let id=null,r=14;
   for(const [p,k] of dots){const dist=e.containerPoint.distanceTo(p);if(dist<r){r=dist;id=k}}
   select(id);
 }
 let moveTimer;
 function viewport(){
   if(!panel.open||!map)return;
   cancelAnimationFrame(mapFrame);
   mapFrame=requestAnimationFrame(()=>{if(panel.open)render()});
   clearTimeout(moveTimer);
   if(!online)return;
   moveTimer=setTimeout(()=>{
     if(!panel.open||!online)return;
     const wide=map.getZoom()<7,p=map.getCenter();
     if(wide===globalView&&(wide||map.distance(area,p)<18000))return;
     globalView=wide;area=[p.lat,p.lng].map(x=>Math.round(x*10)/10);
     clearTimeout(netTimer);const prev=net;net=null;prev?.close();requestArea();
   },450);
 }
 el("pMore").onclick=()=>{limit+=100;render()};
 let listening=null,speech,heard="",until=0,ready=false,lastAir=0;
 const silence=new Int16Array(800);
 const telephony={BAW:"speed bird|speedbird|speed byrd",EZY:"easy|easy jet",EJU:"alpine",EZS:"top swiss",RYR:"ryan air|ryanair",RUK:"blue max",KLM:"k l m|kay el em",VIR:"virgin",SHT:"shuttle",WZZ:"wizz air|whiz air",WUK:"wizz go|whiz go",AFR:"air france",SAS:"scandinavian",DLH:"lufthansa",AAL:"american",UAL:"united",DAL:"delta",UAE:"emirates",QTR:"qatar|guitar",TOM:"tom jet|tomjet",LOG:"logan",EXS:"channex",EIN:"shamrock",THY:"turkish",SVA:"saudia",NAX:"nor shuttle",DHK:"world express",BEL:"bee line",FIN:"finnair",TAP:"air portugal",LOT:"lot",KQA:"kenya",ICE:"ice land air|icelandair",IBE:"iberia",QFA:"qantas",CPA:"cathay",SWR:"swiss",AIC:"air india",GEC:"lufthansa cargo"};
 const words=Object.fromEntries("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu zero one two three four five six seven eight nine".split(" ").map((s,i)=>[s,"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"[i]]));
 Object.assign(words,{alfa:"A",juliett:"J",oh:"0",tree:"3",fife:"5",niner:"9",won:"1",too:"2",to:"2",for:"4",ate:"8"});
 // Match complete identifiers. Never guess a missing digit or substitute a nearby flight.
 const alphabet="Alfa Bravo Charlie Delta Echo Foxtrot Golf Hotel India Juliett Kilo Lima Mike November Oscar Papa Quebec Romeo Sierra Tango Uniform Victor Whiskey X-ray Yankee Zulu Zero One Two Three Four Five Six Seven Eight Niner".split(" ");
 function spokenCall(raw,operators,fallback){
   const id=(raw||"").toUpperCase().replace(/[ -]/g,"");
   if(!/^[A-Z0-9]{2,10}$/.test(id)||/^0+$/.test(id))return null;
   const match=/^([A-Z]{3})([0-9][A-Z0-9]*)$/.exec(id);
   const radio=match&&(operators?.[match[1]]||fallback);
   const known=typeof radio==="string" && /^[A-Z][A-Z -]{1,39}$/i.test(radio)&&! /^(UNKNOWN|NONE|NULL|N-A)$/i.test(radio);
   const phonetic=Array.from(known?match[2]:id,c=>alphabet["ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789".indexOf(c)]);
   if(known){
     const name=radio.toUpperCase()==="KLM"?"KLM":radio.toLowerCase().replace(/\b[a-z]/g,c=>c.toUpperCase());
     phonetic.unshift(name);
   }
   return {label:known?"ATC":"Spelling",words:phonetic.join(" ")};
 }
 function displayCall(a,d){
   const line=el("pSpoken"),spoken=spokenCall(a.flight,geo?.operators,d?.radio);
   line.hidden=!spoken;
   text("pCallKind",spoken?.label||"");
   text("pCallWords",spoken?.words||"");
   line.title=spoken?.label==="ATC"?"Expected radio callsign. Three, four and five may sound like tree, fower and fife.":"Phonetic spelling of the reported ID. The spoken callsign may differ.";
 }
 const aliases=new Map();
 const normalize=s=>s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"")
    .replace(/[^a-z0-9]+/g," ").trim().replace(/\bx ray\b/g,"xray").replace(/\bfox trot\b/g,"foxtrot");
 Object.assign(telephony,{BAW:"speed bird|speedbird|speed byrd|speedbrid|speed brid|speed bierd|speed birds|speed burr|speed bord",
   RYR:"ryanair|ryan air|ryan heir|ryan er",EZY:"easy jet|easyjet|easy",DLH:"lufthansa|luft hansa",
   QTR:"qatar|qatari|guitar|cutter|katari",KLM:"k l m|kay el em|ka el em|klm",AFR:"air france|airfrance",SWA:"southwest|south west",
   BCS:"euro trans|eurotrans",CLX:"cargolux|cargo lux",VLG:"vueling",
   WZZ:"wizz air|whiz air|wiz air",UAE:"emirates|emirats",ITY:"ita airways",
   EIN:"shamrock|sham rock",SIA:"singapore",NKS:"spirit wings",TUI:"tuifly|tui fly",CFE:"flyer"});
 for(const [prefix,names] of Object.entries(telephony)){
   for(const name of [prefix.toLowerCase(),...names.split("|")]){
     const key=normalize(name);aliases.set(key,aliases.has(key)&&aliases.get(key)!==prefix?null:prefix);
   }
 }
 Object.assign(words,{wun:"1",tres:"3",thre:"3",fower:"4",fiver:"5",ait:"8",nina:"9",whisky:"W",juliett:"J",siera:"S"});
 for(const seq of ["zero un deux trois quatre cinq six sept huit neuf","null eins zwei drei vier funf sechs sieben acht neun","cero uno dos tres cuatro cinco seis siete ocho nueve"]){
   seq.split(" ").forEach((v,i)=>words[v]=String(i));
 }
 Object.assign(words,{une:"1",ein:"1",zwo:"2",una:"1"});
 const grouped={};
 for(const seq of ["ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen","dix onze douze treize quatorze quinze seize","diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve","zehn elf zwolf dreizehn vierzehn funfzehn sechzehn siebzehn achtzehn neunzehn"]){
   seq.split(" ").forEach((v,i)=>grouped[v]=String(i+10));
 }
 "twenty thirty forty fifty sixty seventy eighty ninety".split(" ").forEach((s,i)=>grouped[s]=String(10*(i+2)));
 function matchCall(phrase,traffic,nearby=()=>false){
   const tokens=normalize(phrase).split(" "),keys=new Set();
   function readCode(start){
     let suffix="",j=start;
     for(;j<tokens.length&&j<start+10;j++){
       const tok=tokens[j],next=words[tokens[j+1]];
       let part=Object.hasOwn(words,tok)?words[tok]:Object.hasOwn(grouped,tok)?grouped[tok]:/^\d+$/.test(tok)?tok:"";
       if((tok==="double"||tok==="triple")&&next){part=next.repeat(tok==="double"?2:3);j++}
       if(/^[2-9]0$/.test(grouped[tok])&&/^[1-9]$/.test(next)){part=part[0]+next;j++}
       if(!part)break;
       suffix+=part;
     }
     return {suffix,end:j};
   }
   function tail(start,prefix){
     const {suffix}=readCode(start);
     const code=prefix+suffix;
     if(prefix?/^[0-9][A-Z0-9]{1,5}$/.test(suffix):/^[A-Z][A-Z0-9]{4,7}$/.test(code))keys.add(code);
   }
   for(let i=0;i<tokens.length;i++){
     if(/^[a-z]{3}\d[a-z0-9]{1,5}$/.test(tokens[i]))keys.add(tokens[i].toUpperCase());
     if(words[tokens[i]]&&!words[tokens[i-1]])tail(i,"");
     for(let n=3;n>=1;n--){
       const op=aliases.get(tokens.slice(i,i+n).join(" "));
       if(op){tail(i+n,op);break}
     }
   }
   const identifier=a=>(a.flight||"").replace(/[- ]/g,"").toUpperCase();
   if(keys.size){
     const matches=traffic.filter(a=>a.pos&&keys.has(identifier(a)));
     return matches.length===1?matches[0]:null;
   }
   // Treat a bare number as a hint only, never a confirmed identification.
   // Limit it to the address at the start or a short acknowledgement.
   const start=/^(roger|wilco|thanks|merci|gracias|danke)$/.test(tokens[0])?1:0;
   const {suffix,end}=readCode(start);
   if(!/^\d{4}$/.test(suffix)||tokens.slice(start,end).some(t=>/^(to|for|ate|won)$/.test(t)))return null;
   if(end!==tokens.length&&!/^(climb|descend|turn|maintain|contact|cleared|report|roger|wilco|good|ready|request|thanks|thank|continue|standby|radar|identified)$/.test(tokens[end]))return null;
   let match=null;
   for(const a of traffic){
     if(!a.pos||!(a.age<=35)||!nearby(a))continue;
     if(String(a.squawk)===suffix)return null;
     const code=identifier(a);
     if(!/^[A-Z]{3}\d{4}$/.test(code)||code.slice(3)!==suffix)continue;
     if(match)return null;
     match=a;
   }
   return match?{...match,numberOnly:true}:null;
 }

 function endVoice(){
   const old=speech;speech=null;old?.close();ready=false;heard="";until=0;el("pHeard").hidden=true;delete window.airPCM;
 }
 function voice(){
   endVoice();
   if(!el("pVoice").checked||!listening){airLabel();return}
   const ws=speech=endpoint("/airvoice");
   ws.onopen=()=>ws.send(el("pLang").value);
   text("pTip","Starting offline recognition…");
   ws.onmessage=e=>{
     if(speech!==ws)return;
     const msg=JSON.parse(e.data);
     if(msg.ready){ready=true;text("pTip","Listening for callsigns · On this server");return}
     if(!msg.final)return;
     if(msg.phrase.includes("uncertain"))return;
     const a=matchCall(msg.phrase,rows,a=>a.local||
       (map && (home||!netData.world) && map.distance(home||area,a.pos)<=85*1852));
     if(!a||!matches(a,el("pQuery").value.trim().toUpperCase()))return;
     heard=a.id;until=Date.now()+20000;
     text("pHeard",(a.numberOnly?"Possible · ":"Heard · ")+flight(a)+" ↗");el("pHeard").hidden=false;render();
   };
   ws.onclose=()=>{if(speech===ws){endVoice();text("pTip","Recognition unavailable · Toggle to retry")}};
   window.airPCM=(pcm,hz)=>{
     if(ready&&speech===ws&&ws.readyState===1&&ws.bufferedAmount<450000&&hz===Number(el("pBand").value)){
       ws.send(pcm||silence);
     }
   };
 }
 el("pVoice").onchange=()=>{el("pLang").hidden=!el("pVoice").checked;voice()};
 el("pLang").onchange=()=>{try{localStorage.setItem("airLanguage",el("pLang").value)}catch{}voice()};
 try{const lang=localStorage.getItem("airLanguage");if(["fr","de","es"].includes(lang))el("pLang").value=lang}catch{}
 el("pHeard").onclick=()=>{if(heard)select(heard)};
 const airSlider=el("pAirSquelch");
 let airThreshold=3,airUntil=0,airLast=0,airPeak=0;
 function resetAirGate(){airUntil=airLast=airPeak=0}
 function setAirLevel(){
   airThreshold=airSlider.valueAsNumber;
   const label=airThreshold?airThreshold+" dB":"Open";
   el("pAirLevel").textContent=label;airSlider.setAttribute("aria-valuetext",label);
   resetAirGate();
 }
 try{
   const savedLevel=localStorage.getItem("airbandSquelch");
   if(savedLevel!==null && /^(?:[0-9]|1[0-9]|20)$/.test(savedLevel))airSlider.value=savedLevel;
 }catch{}
 setAirLevel();
 airSlider.oninput=()=>{
   setAirLevel();
   try{localStorage.setItem("airbandSquelch",airSlider.value)}catch{}
   if(listening){enableAudio();airLabel()}
 };
 function passAirband(hz,level,spectrum){
   if(!listening || hz!==Number(lastAir))return false;
   // A weak AM carrier can disappear into the noise of the 9.375 kHz
   // meter. Compare two neighbouring, smoothed 312.5 Hz bins near the
   // tuned carrier against the local floor in a 3.125 kHz voice band.
   // Keep the normal wide reading for strong or offset transmissions.
   if(spectrum && airThreshold && level<12){
     const sorted=spectrum.slice().sort();
     const floor=Math.max(32,sorted[20]);
     let peak=0,previous=0;
     for(let i=12;i<28;i++){
       const power=10**((spectrum[i]-floor)/80);
       peak=Math.max(peak,power+previous);
       previous=power;
     }
     const carrier=20*Math.log10(1+Math.max(0,peak-2)/10);
     level=Math.max(level,Math.min(12,Math.floor(carrier)));
   }
   const now=performance.now();
   airLast=now;airPeak=Math.max(airPeak,level);
   // Level is in half-dB units. Bridge short fades without clipping the next word.
   if(level>=2*airThreshold)airUntil=now+240;
   return !airThreshold || now<airUntil;
 }
 function airNeedsOnline(){
   // Until ADS-B is live, a connected radio may be the very same dongle.
   return mode!=="online"&&(localData?.status!=="live"||planeSuspended||!powered||!connected||tvPaused);
 }
 function airLabel(){
   const single=airNeedsOnline();
   el("pListen").disabled=!el("pBand").value||(!listening&&!!(recorder.armed||scanning||survey));
   el("pListen").setAttribute("aria-pressed",String(!!listening));
   text("pListen",listening?"Stop ATC":"Listen to ATC");
   text("pLoud",el("pVolume").value+"%");
   const now=performance.now();
   const state=!listening?"AM · Off":!connected||tvPaused||!airLast||now-airLast>1500?"Waiting for SDR":
     audioFailed||audio?.state!=="running"?"Tap volume for audio":muted||!volume.valueAsNumber?"Muted":
     ((!airThreshold?"Open":airPeak>=2*airThreshold||now<airUntil?"Receiving":"Monitoring")+" · "+airPeak/2+" dB");
   text("pAirState",state);airPeak=0;
   if(!speech)text("pTip",recorder.armed||scanning?"Stop scanning or recording first.":!el("pBand").value?"Add a 118–137 MHz AM preset first.":single&&!listening?"Listening switches the map to Online.":el("pVoice").checked&&listening?"Recognition unavailable · Toggle to retry":listening?"Slide squelch left to Open to check audio":"Select a frequency, then press Listen to ATC.");
 }
 let airportsNear=[],lastChoice="";
 function airMenu(){
   const select=el("pBand");
   if(listening)return; // A location reply must never change audio that's already playing.
   const groups=document.createDocumentFragment();
   function option(group,label,hz,key,title){
     const o=new Option(label,hz);
     o.dataset.key=key;o.title=title||label;
     group.append(o);
   }
   for(const place of airportsNear){
     const group=document.createElement("optgroup");
     group.dataset.airport=place.code;
     group.label=place.name+" · "+place.code+" · "+place.nm+" NM";
     const name=place.name.replace(/ (International )?(Airport|Airfield|Aerodrome)$/i,"");
     for(const [channel,service,hz] of place.channels){
       const ch=(channel/1000).toFixed(3);
       option(group,name+" · "+service+" · "+ch,hz,place.code+"/"+channel,
         group.label+" · "+service+" · Ch "+ch+" · "+(hz/1e6).toFixed(6)+" MHz AM");
     }
     groups.append(group);
   }
   for(const g of library){
     const group=document.createElement("optgroup");group.label=g.name;
     g.channels.forEach((c,i)=>{
       if(c?.mode==="AM"&&c.hz>=118000000&&c.hz<137000000)
         option(group,(c.hz/1e6).toFixed(3)+" · "+(c.name||"CH "+(i+1)),c.hz,"saved/"+g.name+"/"+i+"/"+c.hz);
     });
     if(group.children.length)groups.append(group);
   }
   select.replaceChildren(groups);
   const prev=Array.from(select.options).find(o=>o.dataset.key===lastChoice);
   if(prev)prev.selected=true;
   select.disabled=!select.options.length;
   select.title=select.selectedOptions[0]?.title||"Airband";
   text("pNearby",airportsNear.length?airportsNear.length+" nearby":home?"None within 50 NM":"");
   el("pNearby").title="Within 50 nautical miles of your receiver · OurAirports";
   airLabel();
 }
 function airInit(){
   el("pVolume").value=volume.value;
   airMenu();
 }
 function airTune(){
   const choice=el("pBand").selectedOptions[0];
   if(!choice)return;
   lastChoice=choice.dataset.key;el("pBand").title=choice.title;
   lastAir=choice.value;
   if(!listening)return;
   resetAirGate();airbandGate=passAirband;requestAudio();
   tuneDirect(Number(lastAir),"AM");voice();
 }
 function endAir(){
   endVoice();
   if(!listening)return;
   const prior=listening;listening=null;
   airbandGate=null;resetAirGate();requestAudio();
   if(!prior.powered)setPower(false);
   if(prior.manual||prior.override)tuneDirect(prior.hz,prior.mode,prior.index);
   else activate(prior.index,prior.n);
   muted=prior.muted;volume.value=prior.volume;updateVolume();
   mode=prior.source;online=mode!=="local";
   el("pMode").value=mode;el("pMode").disabled=false;
   if(prior.switched&&panel.open)restart(true);
   if(panel.open)airMenu();
 }
 el("pVolume").oninput=()=>{text("pLoud",el("pVolume").value+"%");if(listening){volume.value=el("pVolume").value;muted=false;updateVolume()}};
 el("pBand").onchange=airTune;
 el("pListen").onclick=()=>{
   if(listening){endAir();return}
   if(recorder.armed||scanning||survey)return;
   const c=bank.channels[selected-1];
   listening={source:mode,muted,volume:volume.value,powered,index:bankIndex,n:selected,manual,override:modeOverride,hz:c.hz,mode:c.mode,
     switched:airNeedsOnline()};
   el("pMode").disabled=true;
   if(listening.switched){mode="online";online=true;restart(true)}
   airTune();if(!powered)setPower(true);
   muted=false;volume.value=el("pVolume").value;updateVolume();enableAudio();airLabel();
 };


 const missing="—",text=(id,v)=>{if(el(id).textContent!==String(v))el(id).textContent=v};
 const fmt=(n,unit="")=>n==null?missing:Math.round(n).toLocaleString("en-GB")+unit;
 const altitude=(a,unit="")=>a.alt==="ground"?"Ground":fmt(a.alt,unit);
 const flight=a=>a.flight||a.id;
 const origin=a=>a.local?"Local SDR":"Online";
 const colour=a=>a.mil?"var(--military)":a.local?"var(--mint)":"var(--lilac)";
 const stateLabels={online:"Online",delay:"Updating",limit:"Online limit reached",delayed:"Data delayed",unavailable:"Feed unavailable",connecting:"Connecting",starting:"Starting receiver",missing:"No SDR connected",
   busy:"Waiting for receiver",stopped:"Stopped",reserved:"Receiver reserved",error:"Receiver unavailable",
   offline:"Reconnecting",mapError:"Map unavailable",live:"Receiving"};
 const hints={limit:"Online allowance reached. Choose Local SDR or try again later.",delayed:"The online feed is stale. Retrying…",unavailable:"Unable to load online aircraft. Retrying…",delay:"Updating area…",busy:"Another session is using the receiver. Retrying automatically.",
   stopped:"Stopped in Advanced settings. Reopen this mode to resume.",reserved:"Choose Aircraft tracking or Automatic in Advanced settings.",missing:"Connect a compatible SDR to start.",
   offline:"Connection lost. Reconnecting…",error:"Could not read from the SDR. Retrying…",
   starting:"Tuning to 1090 MHz…",connecting:"Connecting to Easy SDR…",mapError:"Close and reopen Plane mode to retry."};
 function asset(tag,url){
   return new Promise((resolve,reject)=>{
     const node=document.createElement(tag);
     if(tag==="link"){node.rel="stylesheet";node.href=url}else node.src=url;
     node.onload=resolve;node.onerror=()=>{node.remove();reject(new Error(url))};
     document.head.append(node);
   });
 }
 async function loadMap(){
   if(!loading)loading=Promise.all([
     asset("link","/leaflet.css"),asset("script","/leaflet.js"),
     fetch("/plane.json",{cache:"no-cache"}).then(r=>{if(!r.ok)throw Error("Map");return r.json()})
   ]).catch(e=>{loading=null;throw e});
   return (await loading)[2];
 }
 function createMap(id,geo,airports){
   const map=L.map(id,{minZoom:1,maxZoom:12,preferCanvas:true,zoomControl:false,attributionControl:false,
     zoomSnap:.5,worldCopyJump:false,maxBounds:[[-85,-180],[85,180]],maxBoundsViscosity:1});
   const countryPane=map.createPane("countryNames");
   countryPane.style.cssText="z-index:402;pointer-events:none";
   map.setView([53.5,-1.5],6);
   const base=(name,color,weight,fillColor)=>L.geoJSON(geo[name],{interactive:false,
     style:{color,weight,fill:!!fillColor,fillColor,fillOpacity:1,smoothFactor:.55}});
   base("land","#48677b",1.1,"#203646").addTo(map);
   base("borders","#48677b",1).addTo(map);
   const water=base("lakes","#385a70",.7,"#102535");
   const rivers=base("rivers","#365a70",.95);
   const roads=base("roads","#2f495b",.8);
   const labels=L.layerGroup().addTo(map);
   const track=L.polyline([],{color:"#ffc477",weight:2.5,opacity:.95,interactive:false}).addTo(map);
   function decorate(){
     const z=map.getZoom(),bounds=map.getBounds().pad(.08);
     for(const [layer,min] of [[water,6],[rivers,7],[roads,7.5]]){
       if(z>=min){if(!map.hasLayer(layer))layer.addTo(map)}else layer.remove();
     }
     track.bringToFront();labels.clearLayers();
     const boxes=[];
     // Place larger regions first, reserving their label space before adding cities.
     const size=map.getSize();
     for(const [name,y,x,min,rank] of geo.countries||[]){
       const pos=[y,x];
       if(z<min||!bounds.contains(pos))continue;
       const point=map.latLngToContainerPoint(pos);
       const font=Math.round(Math.max(14,Math.min(25,14+z*1.4-rank*.9)));
       const width=Math.ceil(name.length*font*.79)+10;
       const left=point.x-width/2;
       if(left<0||left+width>size.x||point.y<20||point.y>size.y-44)continue;
       if(boxes.some(([l,t,w])=>Math.abs(point.y-t)<font+12&&left<l+w+8&&l<left+width+8))continue;
       boxes.push([left,point.y,width]);
       const label=document.createElement("span");
       label.textContent=name;label.style.fontSize=font+"px";
       const icon=L.divIcon({className:"pCountry",html:label,iconSize:[width,32],iconAnchor:[width/2,16]});
       L.marker(pos,{icon,interactive:false,keyboard:false,pane:"countryNames"}).addTo(labels);
     }
     function place(name,pos,airport){
       const pt=map.latLngToContainerPoint(pos),w=22+name.length*7;
       if(boxes.some(([x,y,b])=>Math.abs(pt.y-y)<22 && pt.x<x+b && x<pt.x+w))return;
       boxes.push([pt.x,pt.y,w]);
       const span=document.createElement("span");span.textContent=name;
       const icon=L.divIcon({className:airport?"pAirport":"pCity",html:span,iconSize:[w,20],iconAnchor:[3,9]});
       L.marker(pos,{icon,interactive:false,keyboard:false,zIndexOffset:-2000}).addTo(labels);
     }
     for(const [name,y,x,size] of geo.cities){
       if(!bounds.contains([y,x])||size<80000*Math.pow(3,6-z))continue;
       place(name,[y,x],false);
       if(boxes.length>95)break;
     }
     if(airports&&z>=7)for(const [name,y,x,major] of geo.airports){
       if((major||z>=8)&&bounds.contains([y,x]))place(name,[y,x],true);
     }
   }
   map.on("moveend resize",decorate);
   decorate();
   return {map,track};
 }
 window.sdrMap={loadMap,createMap,ask,endpoint,photoViewer};
 async function prepare(){
   geo=await loadMap();
   if(!panel.open||map)return;
   ({map,track}=createMap("pMap",geo,true));
   for(const [prefix,name] of Object.entries(geo.operators||{})){
     const key=normalize(name);
     if(!aliases.has(key))aliases.set(key,prefix);
   }
   map.on("moveend resize",viewport);
   map.on("dragstart",()=>{following=false;auto=false;details()});
   map.on("zoomstart",()=>{if(!fitting)auto=false});
   map.on("click",hit);
   el("pFit").onclick=()=>{auto=true;select(null);fit()};
   el("pPlus").onclick=()=>map.zoomIn();
   el("pMinus").onclick=()=>map.zoomOut();
 }
 let fitting=false;
 function fit(){
   const query=el("pQuery").value.trim().toUpperCase();
   const pts=rows.filter(a=>a.pos&&matches(a,query)).map(a=>a.pos);if(home)pts.push(home);
   if(online && map&&!pts.length)map.setView(area,7);
   if(!map||!pts.length)return;
   fitting=true;
   map.fitBounds(pts,{paddingTopLeft:[52,48],paddingBottomRight:[67,95],maxZoom:8,animate:false});
   fitting=false;
 }
 function centre(pos){
   const size=map.getSize();
   const dx=size.x>640?105:0,dy=size.x<=640?95:0;
   map.panTo(map.unproject(map.project(pos).subtract([dx,dy])),{animate:false});
 }
 function select(id){
   active=id;held=rows.find(v=>v.id===id)||null;following=false;
   if(id){
     auto=false;
     const a=rows.find(v=>v.id===id);
     if(a?.pos)centre(a.pos);
     buttons.get(id)?.scrollIntoView({block:"nearest"});
   }
   render();
 }
 function details(){
   const a=rows.find(v=>v.id===active);
   info.hidden=!a;
   if(!a){if(bioKey){bioKey="";showPhoto(null);route()}return}
   biography(a);displayCall(a,report);
   el("pFlight").style.color=colour(a);
   text("pFlight",flight(a));text("pHex",a.flight?a.id:"ICAO");
   text("pOrigin",origin(a)+(a.pos?" position":" report")+(a.both?" · Seen by both":""));
   el("pOrigin").style.color=a.local?"var(--mint)":"var(--lilac)";
   text("pSquawk",a.squawk||missing);
   el("pSquawk").title=a.squawk?(a.codeLocal??a.local?"Local SDR":"Online"):"No squawk reported";
   text("pAltLabel",a.geometric?"Geometric altitude":"Altitude");text("pAlt",altitude(a," ft"));text("pSpeed",fmt(a.speed," kt"));
   text("pTrack",a.track==null?missing:String(Math.round(a.track)%360).padStart(3,"0")+"°");
   text("pRate",fmt(a.climb," ft/min"));
   text("pAge",a.pos?"Position · "+Math.round(a.age)+"s ago":"Awaiting position");
   el("pFollow").disabled=!a.pos;
   el("pFollow").setAttribute("aria-pressed",String(following));
   text("pFollow",following?"Following":"Follow");
 }
 function marker(a,count){
   let m=icons.get(a.id);
   const chosen=a.id===active;
   if(!m){
     const icon=L.divIcon({className:"pJet",html:jet+'<span></span>',iconSize:[38,38],iconAnchor:[19,19]});
     m=L.marker(a.pos,{icon,keyboard:true,riseOnHover:true,bubblingMouseEvents:false})
       .addTo(map).on("click",()=>select(a.id));
     icons.set(a.id,m);
   }
   m.setLatLng(a.pos);m.setZIndexOffset(chosen?2200:0);
   const node=m.getElement(),svg=node.querySelector("svg"),name=node.querySelector("span");
   node.classList.toggle("local",a.local);node.classList.toggle("late",a.age>15);node.classList.toggle("chosen",chosen);
   const [outline,size,kind]=shapes[shape(a)];
   svg.firstChild.setAttribute("d",outline);svg.style.width=svg.style.height=size+"px";
   node.classList.toggle("mil",!!a.mil);node.classList.toggle("heard",heard===a.id);
   node.title=(a.mil?"Military · ":"")+kind+" · "+(a.type||"")+" "+flight(a)+" · "+origin(a)+" · "+altitude(a," ft")+" · "+fmt(a.speed," kt");
   node.setAttribute("aria-label",node.title);
   svg.style.transform="rotate("+(a.track??0)+"deg)";
   name.textContent=flight(a);name.hidden=false;
   const p=map.latLngToContainerPoint(a.pos),sz=map.getSize();
   name.style.top=p.y>sz.y-86?"-23px":"38px";
   name.style.left=(19+Math.max(0,39-p.x)-Math.max(0,p.x+39-sz.x))+"px";
   if(!chosen&&heard!==a.id&&el("pSpace").checked)name.hidden=!space(p.x,p.y);
 }
 function render(){
   const query=el("pQuery").value.trim().toUpperCase();
   const filtered=rows.filter(a=>matches(a,query));
   if(active&&!filtered.some(a=>a.id===active)){active=null;following=false;held=null}
   if(heard&&!filtered.some(a=>a.id===heard)){heard="";until=0;el("pHeard").hidden=true}
   const bounds=map?.getBounds();
   const mapped=filtered.filter(a=>a.pos&&bounds?.contains(a.pos));
   const ordered=(query?filtered:filtered.filter(a=>a.local||a.id===active||a.pos&&bounds?.contains(a.pos)));
   const page=ordered.slice(0,limit);
   if(active&&!page.some(a=>a.id===active)&&ordered.some(a=>a.id===active))page.unshift(ordered.find(a=>a.id===active));
   el("pMore").hidden=ordered.length<=limit;
   used.clear();const compact=mapped.length>120;
   const primary=compact?mapped.filter(a=>a.local||a.id===active||a.id===heard):mapped;
   dense(compact?mapped.filter(a=>!a.local&&a.id!==active&&a.id!==heard):[]);
   const visible=new Set(primary.map(a=>a.id));
   const present=new Set(rows.map(a=>a.id));
   for(const [id,m] of icons)if(!visible.has(id)){m.remove();icons.delete(id)}
   for(const [id,b] of buttons)if(!page.some(a=>a.id===id)){b.remove();buttons.delete(id)}
   for(const id of paths.keys())if(!present.has(id))paths.delete(id);
   const matching=new Set(filtered.map(a=>a.id));
   for(const [id,b] of buttons)b.hidden=!matching.has(id);
   text("pCount",ordered.length);text("pMapped",mapped.length+" on map");
   el("pFit").disabled=!filtered.some(a=>a.pos);
   el("pFit").title=traffic==="both"&&!query?"Fit all aircraft":"Fit matching aircraft";
   el("pFit").setAttribute("aria-label",el("pFit").title);
   const empty=el("pEmpty");empty.hidden=!!ordered.length;
   const emptyClass=traffic!=="both"&&!query&&["online","live"].includes(status)&&!ordered.length;
   const noTraffic="No "+traffic+" aircraft in view";
   text("pEmpty",emptyClass?noTraffic:status==="online"&&!query?"No aircraft in this area. Pan the map to search elsewhere.":query?"No matching aircraft":status==="live"?"Listening for aircraft. Range depends on your aerial and nearby traffic.":"Waiting for live data");
   const outside=!mapped.length&&ordered.some(a=>a.pos);
   text("pWait",outside?"Aircraft outside view · Use Fit to see them":emptyClass?noTraffic:hints[status]||(status==="online"?"No positions in this area":"")||(!rows.length?"Listening for ADS-B signals…":"Waiting for position reports…"));
   el("pWait").hidden=!!mapped.length||!!query||!!active||!el("pArea").hidden;
   page.forEach((a,i)=>{
     let b=buttons.get(a.id);
     if(!b){
       b=document.createElement("button");b.type="button";b.className="pRow";
       b.innerHTML="<span><b></b><small></small></span><span></span><span></span>";
       b.onclick=()=>select(a.id);buttons.set(a.id,b);
     }
     if(list.children[i+1]!==b)list.insertBefore(b,list.children[i+1]||null);
     b.hidden=false;b.setAttribute("aria-pressed",String(active===a.id));
     b.style.setProperty("--dot",colour(a));
     b.querySelector("b").textContent=flight(a);
     b.querySelector("small").textContent=origin(a)+(a.mil?" · Military":"")+(!a.pos?" · No fix":"");
     b.querySelector("small").style.color=colour(a);
     b.title=a.id+" · "+origin(a)+(a.both?" · Seen by both":"");
     b.children[1].textContent=altitude(a);b.children[2].textContent=fmt(a.speed);
     });
   for(const a of primary)marker(a,mapped.length);
   details();
   const selected=rows.find(a=>a.id===active);
   track?.setLatLngs(selected?.pos?(paths.get(active)||[]).map(p=>p.pos):[]);
   if(following&&selected?.pos&&map.distance(map.getCenter(),selected.pos)>1&&!map.getBounds().pad(-.28).contains(selected.pos))centre(selected.pos);
 }
 function mergeReports(local,remote,age){
   const byId=new Map();
   for(const original of remote){
     const a={...original,local:false,age:original.age+age};
     if(!netData.world&&a.age>35)delete a.pos;
     byId.set(a.id,a);
   }
   for(const raw of local){
     const a={...raw,local:true},b=byId.get(a.id);
     if(!b){byId.set(a.id,a);continue}
     // Prefer a recent radio fix. Never credit a network position to the dongle.
     const best=!b.pos||(a.pos&&(a.age<=10||a.age<=b.age))?a:b;
     byId.set(a.id,{...best,both:true,mil:a.mil||b.mil||(a.mil??b.mil),squawk:a.squawk||b.squawk,codeLocal:!!a.squawk,flight:best.flight||a.flight||b.flight});
   }
   return [...byId.values()];
 }
 function update(data,network=false){
   if(network){netData=data;stamp=data.stamp||0}
   else if(data)localData=data;
   const ls=localData.status,ns=netData.status;
   const live=ls==="live",remote=ns==="online";
   status=mode==="online"?ns:mode==="local"?ls:live?ls:ns;
   if(data?.status==="mapError")status="mapError";
   el("pStatus").classList.toggle("live",live||remote);
   const radio=live?"SDR "+localData.device:stateLabels[ls];
   text("pState",status==="mapError"?stateLabels[status]:mode==="both"?radio+" · "+stateLabels[ns]:
        mode==="online"?stateLabels[ns]:live?"Receiving · "+radio:stateLabels[ls]);
   if(ls==="busy"&&mode!=="online"&&!listening)pauseForPlane();
   const age=elapsed();
   text("pHz",online?(remote?"Online · "+Math.floor(age)+"s ago":stateLabels[ns]):live?"Live · 1 s":"1090 MHz");
   text("pMessages",mode==="online"?(netData.world?"World · OpenSky":"Radius · 85 NM"):live?fmt(localData.messages)+" messages":"Local ADS-B");
   text("pSubtitle",online?(mode==="both"?"1090 MHz + ":"")+(netData.world?"OpenSky":"adsb.lol"):"ADS-B · 1090 MHz");
   text("pCredit",netData.world?"Traffic · OpenSky Network":"Traffic · adsb.lol (ODbL)");
   el("pCredit").href=netData.world?"https://opensky-network.org/":"https://www.adsb.lol/docs/open-data/api/";
   const previous=rows.some(a=>a.pos&&included(a));
   if(netData.world&&(!network||!data)&&rows.length>500&&mode==="online"){
     const now=Date.now()/1000;for(const a of rows)if(a.id===active)a.age=(a.base??=a.age)+(now-(a.since??=now));
     details();return
   }
   rows=mergeReports(localData.aircraft||[],netData.aircraft||[],age)
     .sort((a,b)=>Number(!!b.pos)-Number(!!a.pos)||Number(b.local)-Number(a.local)||flight(a).localeCompare(flight(b)));
   const now=Date.now();
   if(active){
     const fresh=rows.find(a=>a.id===active);
     if(fresh)held={...fresh,received:now};
     else if(online&&held&&now-(held.received??=now)<150000)rows.unshift({...held,age:held.age+(now-held.received)/1000});
   }
   for(const a of rows){
     if(!a.pos||netData.world&&!a.local&&a.id!==active)continue;
     const history=paths.get(a.id)||[],tail=history.at(-1);
     const t=now-a.age*1000;
     if(tail&&(t-tail.t>(netData.world?180000:35000)||t<tail.t-2000||Math.abs(a.pos[1]-tail.pos[1])>180))history.length=0;
     if(!history.length||tail.pos[0]!==a.pos[0]||tail.pos[1]!==a.pos[1])history.push({pos:a.pos,t,alt:a.alt,speed:a.speed});
     while(history.length>300||history[0]?.t<now-300000)history.shift();
     paths.set(a.id,history);
   }
   if(auto&&!online&&map&&rows.some(a=>a.pos&&included(a)&&(!previous||!map.getBounds().pad(-.07).contains(a.pos))))fit();
   render();
 }
 function elapsed(){return online&&stamp?Math.max(0,Date.now()/1000-stamp):0}
 function stopFeed(){
   clearTimeout(reconnect);clearTimeout(netTimer);
   const old=link,request=net;link=net=null;old?.close();request?.close();
   stamp=0;localData={status:"connecting"};netData={status:"connecting"};
 }
 function reset(){
   stopFeed();
   auto=true;active=null;following=false;paths.clear();
   el("pQuery").value="";el("pArea").hidden=true;
   el("pMode").value=mode;el("pCredit").hidden=!online;
   text("pSubtitle",mode==="both"?"1090 MHz + adsb.lol":online?"Network traffic":"ADS-B · 1090 MHz");
   update();
 }
 function restart(keep=false){
   reset();
   if(mode==="online")resumeFromPlane();
   if(!keep&&!online&&map)map.setView(home||[53.5,-1.5],6,{animate:false});
   if(!map||!panel.open)return;
   if(online){if(!keep)map.setView(home||area,7,{animate:false});const p=map.getCenter();area=[p.lat,p.lng].map(x=>Math.round(x*10)/10);globalView=map.getZoom()<7;requestArea()}
   if(mode!=="online")connectPlane();
 }
 el("pMode").onchange=()=>{setSource(el("pMode").value);restart()};
 el("pArea").onclick=()=>{
   const p=map.getCenter();area=[p.lat,p.lng].map(x=>Math.round(x*10)/10);
   try{localStorage.setItem(areaKey,JSON.stringify(area))}catch{}
   el("pArea").hidden=true;auto=true;select(null);
   clearTimeout(netTimer);const old=net;net=null;old?.close();
   update({status:"connecting"},true);requestArea();
 };
 function requestArea(){
   if(!panel.open||!online||document.hidden||net)return;
   const ws=net=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+"/planes-online");
   netLast=Date.now();
   ws.onopen=()=>{if(ws===net)ws.send(JSON.stringify({lat:area[0],lon:area[1],world:globalView}))};
   function done(data){
     if(ws!==net)return;
     net=null;ws.close();update(data,true);
     netTimer=setTimeout(requestArea,Math.min(86400,data.retry||20)*1000);
   }
   ws.onmessage=e=>done(JSON.parse(e.data));ws.onclose=()=>done({status:"unavailable"});
 }
 document.addEventListener("visibilitychange",()=>{
   if(panel.open&&online&&!document.hidden&&!net&&netData?.status!=="limit"&&(!stamp||elapsed()>=20)){
     clearTimeout(netTimer);requestArea();
   }
 });
 function connectPlane(){
   if(!panel.open||mode==="online"||link)return;
   const ws=link=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+streamHost+"/planes");
   last=Date.now();
   ws.onmessage=e=>{if(ws===link){last=Date.now();update(JSON.parse(e.data))}};
   ws.onclose=()=>{
     if(ws!==link)return;
     link=null;update({status:"offline"});
     reconnect=setTimeout(connectPlane,2500);
   };
 }
 function tick(){
   text("pClock",new Date().toISOString().slice(11,19)+" UTC");
   airLabel();
   if(heard&&until<Date.now()){heard="";el("pHeard").hidden=true;render()}
   if(online&&stamp){
     if(elapsed()>(netData.world?215:55))update({status:"delayed"},true);
     else if(mode==="online"||!link)update();
   }
   if(net&&Date.now()-netLast>9500)net.close();
   if(link&&Date.now()-last>9000){update({status:"offline"});link.close()}
 }
 launch.onclick=async()=>{
   if(launch.hidden||survey||panel.open)return;
   const id=++attempt;
   setTraffic("both");
   panel.showModal();el("pExit").focus();auto=true;el("pQuery").value="";
   airInit();reset();tick();watch=setInterval(tick,1000);
   try{
     await prepare();
     if(id!==attempt||!panel.open)return;
     map.invalidateSize();restart();locate("get",true);
   }catch(e){if(id===attempt)update({status:"mapError"})}
 };
 el("pExit").onclick=()=>panel.close();
 el("pDeselect").onclick=()=>select(null);
 el("pQuery").oninput=()=>{limit=100;list.scrollTop=0;render()};
 el("pFollow").onclick=()=>{following=!following;render()};
 panel.addEventListener("close",()=>{
   ++attempt;clearInterval(watch);clearTimeout(moveTimer);endAir();stopFeed();active=null;held=null;
   stamp=0;rows=[];render();auto=true;resumeFromPlane();
 });
 window.addEventListener("resize",resize);
 window.addEventListener("pagehide",()=>{if(panel.open)panel.close()});
 resize();
})();
