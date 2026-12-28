"use strict";
(()=>{
  const el=id=>document.getElementById(id), api="/account/recordings";
  // The desktop helper owns the recording files and the OS-specific locks.
  // Signed-in dashboards continue to use their authenticated HTTP routes.
  const receiver=document.currentScript.dataset.receiver;
  let objectURL=null;
  function requestReceiver(command) {
    return new Promise((resolve,reject)=>{
      const ws=new WebSocket("ws://"+receiver+"/activity"), chunks=[];
      const fail=()=>reject(Error("Recording unavailable. Check the receiver and try again."));
      let timer;
      function resetTimer(){
        clearTimeout(timer);
        timer=setTimeout(()=>{ws.close();fail()},30000);
      }
      resetTimer();
      ws.onopen=()=>ws.send(command);
      ws.onclose=()=>{clearTimeout(timer);fail()};
      ws.onmessage=({data})=>{
        if(typeof data!=="string"){chunks.push(data);resetTimer();return}
        try{
          const result=JSON.parse(data);
          if(result.ok===false)reject(Error(result.message));
          else if(command==="list"&&Array.isArray(result.clips))resolve(result.clips);
          else if(result.ok)resolve();
          else{
            const blob=new Blob(chunks,{type:"audio/mpeg"});
            if(blob.size && blob.size===result.size)resolve(blob);
            else fail();
          }
        }catch{fail()}
        finally{clearTimeout(timer);ws.close()}
      };
    });
  }
  const panel=el("activity"), day=el("actDate"), frequency=el("actFreq"), rows=el("actRows");
  const playerBox=el("actPlayer"), audio=el("clipAudio"), confirm=el("eraseClip"), notice=el("actMessage");
  const paths={
    activity:'M2 12h5l3-9 4 18 3-9h5',
    close:'M6 6l12 12M18 6 6 18',
    refresh:'M20 4v6h-6M4 20v-6h6M20 10a8 8 0 0 0-14-3M4 14a8 8 0 0 0 14 3',
    play:'M6 4l13 8-13 8Z',pause:'M5 4h5v16H5zM14 4h5v16h-5z',
    download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
    trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
    audio:'M3 10v4M7.5 6v12M12 2v20M16.5 6v12M21 10v4'
  };
  function node(tag,cls,text) {
    const n=document.createElement(tag);
    if(cls) n.className=cls;
    if(text!==undefined) n.textContent=text;
    return n;
  }
  function glyph(key) {
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d',paths[key]);svg.append(path);
    return svg;
  }
  function icon(button,key,name){
    button.title=name;
    button.setAttribute("aria-label",name);
    button.replaceChildren(glyph(key));
    return button;
  }
  const open=icon(node("button"),"activity","Activity · Recording library");
  open.id="openActivity";open.setAttribute("aria-haspopup","dialog");open.setAttribute("aria-controls","activity");
  (el("openTV")||document.querySelector(".radio header span")).before(open);
  el("actTitle").before(glyph("activity"));
  el("actEmpty").prepend(glyph("audio"));
  icon(el("actReload"),"refresh","Refresh recordings").onclick=()=>load(true);
  icon(el("actClose"),"close","Close activity").onclick=()=>panel.close();
  icon(el("actStop"),"close","Stop playback").onclick=stop;
  let clips=[], current=null, deleting=null, byFreq=false, limit=40, timer, version=0;
  const dateOf=c=>c.start.slice(0,10), timeOf=c=>c.start.slice(11,19);
  const fmtDay=d=>new Date(d+"T12:00:00").toLocaleDateString("en-GB",{day:"numeric",month:"short",year:"numeric"});
  const two=n=>String(n).padStart(2,"0");
  function duration(n,total=false){
    const s=Math.max(n?1:0,Math.round(n)),h=Math.floor(s/3600),m=Math.floor(s/60)%60;
    if(total) return h?h+"h "+two(m)+"m":m?m+"m "+two(s%60)+"s":s+"s";
    return (h?h+":":"")+two(m)+":"+two(s%60);
  }
  const size=n=>n>=1e9?(n/1e9).toFixed(2)+" GB":n>=1e6?(n/1e6).toFixed(1)+" MB":n?Math.ceil(n/1000)+" KB":"0 MB";
  const label=c=>c.title||c.frequency;
  const describe=c=>label(c)+" · "+fmtDay(dateOf(c))+" · "+timeOf(c);
  function options(select,all,entries){
    const old=select.value;
    select.replaceChildren(new Option(all,""),...entries.map(([v,t])=>new Option(t,v)));
    select.value=old;
    if(select.selectedIndex<0) select.selectedIndex=0;
    select.disabled=!clips.length;
  }
  function filters(){
    options(day,"All dates",[...new Set(clips.map(dateOf))].map(d=>[d,fmtDay(d)]));
    const freqs=[...new Set(clips.map(c=>c.frequency))].sort((a,b)=>parseFloat(a)-parseFloat(b));
    options(frequency,"All frequencies",freqs.map(f=>[f,f]));
  }
  function markPlayback(){
    for(const btn of rows.querySelectorAll(".play")){
      const active=current?.id===btn.dataset.key && !audio.paused;
      btn.parentNode.classList.toggle("isPlaying",active);
      icon(btn,active?"pause":"play",(active?"Pause ":"Play ")+btn.dataset.description);
    }
  }
  function stop(){
    current=null;audio.pause();audio.removeAttribute("src");audio.load();
    if(objectURL)URL.revokeObjectURL(objectURL);
    objectURL=null;
    playerBox.hidden=true;markPlayback();
  }
  async function play(c){
    notice.textContent="";
    if(current?.id===c.id && !audio.paused) {audio.pause();return}
    if(current?.id!==c.id || audio.error) {
      stop();current=c;
      if(receiver){
        try{
          const blob=await requestReceiver("read:"+c.id);
          if(current!==c)return;
          audio.src=objectURL=URL.createObjectURL(blob);
        }catch(error){
          if(current===c){stop();notice.textContent=error.message}
          return;
        }
      }else audio.src=api+"/"+c.id+"/play";
      playerBox.querySelector("b").textContent=describe(c);
      playerBox.hidden=false;
    }
    audio.play().catch(error=>{
      if(error.name!=="AbortError" && current?.id===c.id) notice.textContent="Could not play this recording. Refresh and try again.";
    });
  }
  audio.onplay=()=>{flush();markPlayback()};
  audio.onpause=markPlayback;
  audio.onended=stop;
  function addClip(c){
    const row=node("div","actClip");
    const btn=node("button","actIcon play");
    btn.dataset.key=c.id;btn.dataset.description=describe(c);btn.onclick=()=>play(c);
    const title=node("div","actName",label(c));
    title.title=c.name;
    const extra=byFreq?fmtDay(dateOf(c)):(c.title?c.frequency:"");
    if(extra) title.append(node("small","",extra));
    const link=icon(node("a","actIcon"),"download","Download "+c.name);
    link.href=receiver?"#":api+"/"+c.id+"/download";link.download=c.name;
    if(receiver)link.onclick=async event=>{
      event.preventDefault();
      try{
        const file=node("a");
        file.href=URL.createObjectURL(await requestReceiver("read:"+c.id));
        file.download=c.name;file.click();
        setTimeout(()=>URL.revokeObjectURL(file.href),30000);
      }catch(error){notice.textContent=error.message}
    };
    const erase=icon(node("button","actIcon erase"),"trash","Delete "+describe(c));
    erase.onclick=()=>{
      deleting=c;
      el("eraseInfo").textContent=describe(c)+" · "+duration(c.seconds)+". This permanently deletes "+c.name+" from the server.";
      confirm.showModal();
    };
    row.append(btn,node("time","",timeOf(c)),title,node("span","length",duration(c.seconds)),link,erase);
    rows.append(row);
  }
  function render(){
    const list=clips.filter(c=>(!day.value||dateOf(c)===day.value)&&(!frequency.value||frequency.value===c.frequency));
    const totals=new Map();
    let seconds=0,bytes=0;
    for(const c of list){
      const row=totals.get(c.frequency)||{channel:label(c),freq:c.frequency,count:0};
      row.count++;
      if(row.channel!==label(c)) row.channel=c.frequency;
      totals.set(c.frequency,row);
      seconds+=c.seconds;bytes+=c.size;
    }
    el("actCount").textContent=list.length.toLocaleString("en-GB");
    el("actChannels").textContent=totals.size;
    el("actDuration").textContent=duration(seconds,true);
    el("actStorage").textContent=size(bytes);
    el("actEmpty").hidden=!!list.length;
    el("actEmpty").querySelector("h3").textContent=clips.length?"No matching recordings":"No recordings yet";
    el("actEmpty").querySelector("p").textContent=clips.length?"Try a different date or frequency.":
      "Select Remote in Advanced settings, then press Record. Completed transmissions will appear here.";
    el("actRecent").hidden=!list.length;
    el("actStats").hidden=!list.length||!!frequency.value;
    const bars=el("actBars");
    bars.replaceChildren();
    const top=[...totals.values()].sort((a,b)=>b.count-a.count).slice(0,5);
    for(const row of top){
      const btn=node("button","actRank");
      btn.title="Filter by "+row.freq;
      const track=node("i"),bar=node("em");
      bar.style.width=100*row.count/top[0].count+"%";track.append(bar);
      btn.append(node("span","",row.channel),track,node("strong","",row.count));
      btn.onclick=()=>{frequency.value=row.freq;reset();frequency.focus()};
      bars.append(btn);
    }
    el("actHeading").textContent=byFreq?"By frequency":"Recent activity";
    el("actByDay").setAttribute("aria-pressed",String(!byFreq));
    el("actByFreq").setAttribute("aria-pressed",String(byFreq));
    if(byFreq) list.sort((a,b)=>parseFloat(a.frequency)-parseFloat(b.frequency));
    rows.replaceChildren();
    let last;
    for(const c of list.slice(0,limit)){
      const group=byFreq?c.frequency:dateOf(c);
      if(group!==last) rows.append(node("h4","",byFreq?group:fmtDay(group)));
      last=group;
      addClip(c);
    }
    el("actMore").hidden=list.length<=limit;
    markPlayback();
  }
  function reset(){limit=40;render();el("actScroll").scrollTop=0}
  day.onchange=frequency.onchange=reset;
  el("actMore").onclick=()=>{limit+=40;render()};
  el("actByDay").onclick=()=>{byFreq=false;limit=40;render()};
  el("actByFreq").onclick=()=>{byFreq=true;limit=40;render()};
  async function load(force=false){
    const request=++version;
    try {
      let data;
      if(receiver)data=await requestReceiver("list");
      else{
        const response=await fetch(api,{cache:"no-store"});
        if(!response.ok) throw Error(response.status===401?"Sign in again to see recordings.":"Unable to load recordings. Try refreshing.");
        data=await response.json();
      }
      if(request!==version||!panel.open)return;
      if(force||data.length!==clips.length||data.some((c,i)=>c.id!==clips[i].id)){
        clips=data;
        if(current&&!clips.some(c=>c.id===current.id))stop();
        filters();render();
      }
      if(force||notice.dataset.failed) {
        notice.textContent="";
        delete notice.dataset.failed;
      }
    } catch(err){if(request===version){notice.dataset.failed="yes";notice.textContent=err.message}}
  }
  el("eraseCancel").onclick=()=>confirm.close();
  el("eraseConfirm").onclick=async()=>{
    const c=deleting;
    if(!c)return;
    ++version;el("eraseConfirm").disabled=true;
    if(current?.id===c.id)stop();
    try {
      if(receiver)await requestReceiver("delete:"+c.id);
      else{
        const response=await fetch(api+"/delete",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:c.id})});
        if(!response.ok)throw Error((await response.json()).message||"Unable to delete recording.");
      }
      clips=clips.filter(x=>x.id!==c.id);filters();render();
      notice.textContent="Recording deleted.";
    }catch(err){notice.textContent=err.message}
    finally{el("eraseConfirm").disabled=false;confirm.close()}
  };
  confirm.onclose=()=>{deleting=null};
  open.onclick=()=>{
    panel.showModal();el("actScroll").scrollTop=0;
    notice.textContent="Loading recordings…";load(true);
    timer=setInterval(()=>{if(!document.hidden&&!confirm.open)load()},10000);
  };
  panel.onclose=()=>{clearInterval(timer);++version;stop()};
  filters();
})();
