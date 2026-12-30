"use strict";
// Build only windows the actual receiver can sample together. The same planner
// is used for local searches and normal, favourite and multi-group listening.
const Search=(()=>{
  const el=id=>document.getElementById(id);
  const panel=el("finder"),source=el("findSource"),list=el("findList");
  const status=el("findStatus"),run=el("runSearch"),apply=el("findApply"),progress=el("findProgress");
  const type=c=>["AM","NFM"].includes(c.mode)?"voice":c.mode;
  function windows(channels,presets=false) {
    const sorted=channels.filter(Boolean).sort((a,b)=>type(a).localeCompare(type(b))||a.hz-b.hz);
    const result=[];
    for(const c of sorted) {
      const row=result.at(-1),kind=type(c);
      const span=kind==="voice"?440000:400000;
      // Keep overlapping wide FM passbands in separate preset windows.
      // Discovery still uses the full search grid.
      if(!row || type(row[0])!==kind || c.hz-row[0].hz>span ||
         (presets && kind==="WFM" && c.hz-row.at(-1).hz<200000) ||
         row.length>=({voice:40,WFM:5}[kind]||1)) result.push([c]);
      else row.push(c);
    }
    return result;
  }
  function dabGrid() {
    const bases=[174928,181936,188928,195936,202928,209936,216928,223936];
    return bases.flatMap((base,i)=>Array.from("ABCD",(letter,j)=>({
      name:"DAB "+(i+5)+letter,hz:(base+j*1712)*1000,mode:"DAB"
    })));
  }
  const bands=[
    ["UK FM Radio","UK FM Radio · 87.5–107.9 MHz",()=>Array.from({length:205},(_,i)=>({
      name:((875+i)/10).toFixed(1)+" FM",hz:87500000+i*100000,mode:"WFM"}))],
    ["UK DAB Radio","DAB / DAB+ · All stations",dabGrid],
    ["Local air","Aviation · 118–137 MHz · AM",()=>Array.from({length:2280},(_,i)=>({
      name:"Air "+(118+i/120).toFixed(5),hz:118000000+Math.round(i*25000/3),mode:"AM"}))]
  ];
  let sources=[],results=[],chosen,local,commit,selectedSource;
  function choice(label,value,detail,checked) {
    const item=document.createElement("label"),input=document.createElement("input");
    input.type="checkbox";input.checked=checked;
    input.onchange=()=>{
      if(input.checked) chosen.add(value); else chosen.delete(value);
      buttons();
    };
    if(checked) chosen.add(value);
    const small=document.createElement("small");
    small.textContent=detail;
    item.append(input,document.createTextNode(label),small);
    list.append(item);
  }
  function buttons() {
    apply.disabled=!!survey || !chosen.size;
    apply.hidden=local && !results.length;
    apply.textContent=local?(selectedSource===bands[0]?"Add to UK FM Radio":"Add "+chosen.size+" to new group"):
      "Save & scan "+chosen.size+(chosen.size===1?" group":" groups");
  }
  function reset() {
    results=[];chosen=new Set();
    list.replaceChildren();status.textContent="";
    progress.hidden=true;
    buttons();
  }
  function open(isLocal,groups,index,callback) {
    local=isLocal;commit=callback;
    el("findBack").textContent="Back";
    run.disabled=source.disabled=false;
    el("findBand").hidden=!local;
    el("findTitle").textContent=local?"Find local signals":"Scan groups";
    el("findHint").textContent=local?
      "Listening pauses during the search. FM stations get a second pass for RDS names. Repeat to catch short calls.":
      "Scan every saved channel in each selected group, then repeat. Hold stays on a channel. Skip moves on.";
    el("findBand").hidden=run.hidden=!local;
    reset();
    if(local) {
      sources=[...bands,...groups.filter(g=>g.name!==bands[0][0] && g.channels.some(c=>c && c.mode!=="DAB")).map(g=>[
        "Local "+g.name.slice(0,26),g.name,()=>g.channels.flatMap((c,i)=>c && c.mode!=="DAB"?[{...c,name:c.name||"CH "+(i+1)}]:[])
      ])];
      source.replaceChildren(...sources.map((entry,i)=>new Option(entry[1],i)));
      const group=groups[index];
      if(group.name.startsWith("UK DAB")) source.value="1";
      else if(group.name.startsWith("UK Aviation")) source.value="2";
      else if(!group.name.startsWith("UK FM") && index && sources.some(s=>s[1]===group.name))
        source.value=String(sources.findIndex(s=>s[1]===group.name));
    } else {
      const prior=tourNames.filter(n=>groups.some(g=>g.name===n));
      groups.forEach((g,i)=>choice(g.name,g.name,String(g.channels.filter(Boolean).length),
        prior.length?prior.includes(g.name):i===index));
      buttons();
    }
    if(local) describeBand();
    panel.showModal();panel.querySelector(".prefsScroll").scrollTop=list.scrollTop=0;
  }
  function describeBand() {
    const dab=sources[Number(source.value)]===bands[1];
    el("repeatSearch").closest("label").hidden=dab;
    run.textContent=dab?"Scan DAB":"Search";
    el("findHint").textContent=dab?
      "Scans all 32 UK DAB blocks. Stations are saved together in UK DAB Radio. Your favourites stay in place.":
      "Listening pauses during the search. FM stations get a second pass for RDS names. Repeat to catch short calls.";
  }
  function dabProgress() {
    const c=survey.batches[survey.index][0];
    status.textContent=c.name+" · "+(survey.index+1)+" of "+survey.batches.length+
      " · "+survey.hits.size+" stations found";
  }
  function sampleDab(frame,end) {
    const state=survey;
    const c=state.batches[state.index][0];
    state.frames++;
    const level=new Uint8Array(frame)[end]/2;
    state.peak=Math.max(state.peak,level);
    if(frame.byteLength>end+44 && new DataView(frame).getUint32(end+40)===0x4441423a) {
      const info=JSON.parse(new TextDecoder().decode(new Uint8Array(frame,end+44)));
      if(info.error) {stop("DAB decoder unavailable. Your saved stations are unchanged.");return}
      for(const [sid,label] of info.stations) {
        if(!state.seen.has(sid)) state.lastName=state.frames;
        state.seen.add(sid);
        const previous=state.hits.get(sid);
        if(!previous || previous.strength<state.peak)
          state.hits.set(sid,{strength:state.peak,c:{hz:c.hz,mode:"DAB",sid,name:label.slice(0,40),star:false}});
      }
      dabProgress();
    }
    // Visit every block, independent of voice squelch. Allow time for the
    // broadcaster to cycle through the complete service directory.
    const quiet=state.frames>=22 && state.peak<13 && !state.seen.size;
    const complete=state.seen.size && state.frames>=112 && state.frames-state.lastName>=65;
    if(!quiet && !complete && state.frames<285) return;
    if(++state.index<state.batches.length) nextBatch();
    else stop();
  }
  async function finishDab(state,error) {
    survey=null;
    progress.hidden=true;
    run.disabled=true;
    if(!error && socket?.readyState===WebSocket.OPEN) tuneWindow(true);
    else desired=plans[selected];
    const channels=[...state.hits.values()].map(hit=>hit.c);
    if(error || !channels.length || !panel.open) {
      status.textContent=error || "No stations decoded. Your saved stations are unchanged.";
      run.disabled=source.disabled=false;
      describeBand();
      return;
    }
    status.textContent="Saving "+channels.length+" stations…";
    try {
      await commit(channels,bands[1][0],false);
      status.textContent=channels.length+" stations found and saved in UK DAB Radio.";
      el("findHint").textContent="Use the thumbwheel to choose a station.";
      el("findBand").hidden=run.hidden=true;
      el("findBack").textContent="Listen";
    } catch(e) {
      status.textContent=e.message;
      run.disabled=source.disabled=false;
      describeBand();
    }
  }
  function nextBatch() {
    const batch=survey.batches[survey.index];
    const plan=Array(40).fill(null);
    batch.forEach((c,i)=>plan[i]=survey.dab?[c.hz,"DAB",0]:[c.hz,c.mode]);
    survey.plan=JSON.stringify(plan);
    survey.frames=0;
    survey.values=batch.map(()=>[]);
    progress.value=survey.index;
    if(survey.dab) {
      survey.peak=survey.lastName=0;
      survey.seen=new Set();
      dabProgress();
      tuneWindow(true);
      return;
    }
    const step=survey.rds?"Reading RDS names":"Pass "+survey.pass;
    status.textContent=step+" · "+(survey.index+1)+" of "+survey.batches.length+
      " · "+(batch[0].hz/1e6).toFixed(survey.rds?1:4)+" MHz"+
      (survey.rds?" · "+survey.named+" named":"");
    tuneWindow(true);
  }
  function sample(frame) {
    if(frame.byteLength<1680) return;
    const flags=new Uint8Array(frame,40,40);
    const end=1680+flags.reduce((n,v)=>n+1600*v,0);
    if(survey.dab) {sampleDab(frame,end);return}
    if(survey.rds) {
      // Only accept the optional name trailer on the matching, acknowledged
      // single-station plan. Never reuse text from a previously tuned station.
      const extra=frame.byteLength>end+40 ? new TextDecoder().decode(new Uint8Array(frame,end+40)) : "";
      const name=extra.startsWith("RDS:")?extra.slice(4).trim():"";
      if(name && name.length<=8) {
        survey.rds[survey.index].c.name=name;
        survey.named++;
      } else if(++survey.frames<132) return;
      if(++survey.index===survey.batches.length) stop();
      else nextBatch();
      return;
    }
    const strengths=frame.byteLength>=end+40?new Uint8Array(frame,end,40):new Uint8Array(40);
    survey.values.forEach((values,i)=>values.push(strengths[i]/2));
    if(++survey.frames<6) return;
    survey.batches[survey.index].forEach((c,i)=>{
      const samples=survey.values[i].sort((a,b)=>b-a);
      const strength=samples[2];
      if(strength<Math.max(6,squelch.valueAsNumber)) return;
      const old=survey.hits.get(c.hz);
      if(!old || strength>old.strength) survey.hits.set(c.hz,{c,strength});
    });
    if(++survey.index===survey.batches.length) {
      if(!el("repeatSearch").checked) {stop();return}
      survey.index=0;survey.pass++;
    }
    nextBatch();
  }
  function stop(error) {
    if(!survey) return;
    if(survey.dab) {finishDab(survey,error);return}
    const found=Array.from(survey.hits.values()).sort((a,b)=>b.strength-a.strength);
    if(!survey.rds) {
      results=[];
      for(const hit of found) {
        const spacing=hit.c.mode==="WFM"?110000:hit.c.mode==="AM"?9000:0;
        if(!results.some(r=>Math.abs(r.c.hz-hit.c.hz)<spacing)) results.push(hit);
      }
      results.sort((a,b)=>a.c.hz-b.c.hz);
      const fm=results.filter(r=>r.c.mode==="WFM" && r.c.hz>=87500000 && r.c.hz<108000000);
      if(!error && panel.open && fm.length) {
        survey.rds=fm;
        survey.named=survey.index=0;
        survey.batches=fm.map(r=>[r.c]);
        progress.max=fm.length;
        run.textContent="Finish now";
        el("repeatSearch").disabled=true;
        nextBatch();
        return;
      }
    }
    const suffix=survey.rds?" · "+survey.named+" with RDS names":"";
    survey=null;
    run.textContent="Search";
    el("repeatSearch").disabled=false;
    source.disabled=false;
    progress.hidden=true;
    if(!error && socket?.readyState===WebSocket.OPEN) tuneWindow(true);
    else desired=plans[selected];
    status.textContent=error || (results.length?results.length+(results.length===1?" possible signal":" possible signals")+suffix:
      "No signals above squelch. Try again or lower squelch.");
    results.forEach(({c,strength},i)=>choice(c.name||c.mode,i,
      (c.hz/1e6).toFixed(6).replace(/0+$/,"").replace(/\.$/,"")+" MHz · "+strength.toFixed(0)+" dB",true));
    buttons();
  }
  source.onchange=()=>{reset();describeBand()};
  run.onclick=()=>{
    if(survey) {stop();return}
    if(recorder.running) {status.textContent="Switch off remote recording before searching for new stations.";return}
    reset();
    if(!connected || socket?.readyState!==WebSocket.OPEN) {
      status.textContent="No live receiver. Close this window and run the connection test.";
      return;
    }
    selectedSource=sources[Number(source.value)];
    const batches=windows(selectedSource[2]());
    if(!batches.length) {status.textContent="This group is empty.";return}
    survey={batches,index:0,hits:new Map(),pass:1,dab:selectedSource===bands[1]};
    run.textContent=survey.dab?"Finish now":"Stop search";source.disabled=true;
    progress.max=batches.length;progress.hidden=false;
    nextBatch();
  };
  apply.onclick=async()=>{
    apply.disabled=true;
    try {
      if(local) await commit(results.filter((_,i)=>chosen.has(i)).map(({c})=>({name:c.name,hz:c.hz,mode:c.mode,star:false})),selectedSource[0],selectedSource===bands[0]);
      else await commit([...chosen]);
      panel.close();
    } catch(error) {status.textContent=error.message;buttons()}
  };
  el("findBack").onclick=()=>panel.close();
  panel.addEventListener("close",()=>{if(survey) stop()});
  return {windows,open,sample,stop};
})();
