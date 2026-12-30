"use strict";
const Library=(()=>{
  const el=id=>document.getElementById(id);
  const panel=el("library"), menu=el("groups"), form=el("channelForm");
  const mhz=hz=>(hz/1e6).toFixed(6);
  const label=i=>"Channel "+String(i+1).padStart(2,"0");
  const empty=name=>({name,channels:[],selected:1,favOnly:false});
  const used=g=>g.channels.filter(Boolean).length;
  function nextFree(g) {
    const gap=g.channels.indexOf(null);
    return gap<0?g.channels.length:gap;
  }
  // Prevent a typo in a sparse slot number from allocating an enormous array.
  const validSlot=i=>Number.isInteger(i) && i>=0 && i<100000;
  function withoutQuick(g) {
    g.channels.forEach(c=>{if(c) delete c.quick});
    return g;
  }
  function put(g,i,value) {
    while(g.channels.length<=i) g.channels.push(null);
    g.channels[i]=value;
    while(g.channels.length && !g.channels.at(-1)) g.channels.pop();
  }
  const check=(test,message)=>{ if(!test) throw new Error(message); };
  function frequency(value) {
    const s=String(value).trim().replace(",",".");
    check(/^\d+(\.\d{1,6})?$/.test(s),"Enter a frequency in MHz with up to six decimal places.");
    const hz=Math.round(Number(s)*1e6);
    check(hz>=25000000 && hz<=1750000000,"Choose a frequency from 25 to 1750 MHz.");
    return hz;
  }
  const titleDab="UK DAB Radio";
  const stationNames=new Intl.Collator("en-GB",{numeric:true,sensitivity:"base",ignorePunctuation:true});
  function compareDab(a,b) {
    if(!a || !b) return Number(!a)-Number(!b);
    return Number(!a.name)-Number(!b.name) || stationNames.compare(a.name,b.name)
      || a.hz-b.hz || (a.sid||0)-(b.sid||0);
  }
  const stationKey=c=>c.sid?c.hz+"/"+c.sid:c.hz;
  function validate(groups) {
    check(Array.isArray(groups)&&groups.length,"Add at least one group.");
    return groups.map(g=>{
      check(typeof g?.name==="string" && g.name.trim() && g.name.length<=36,"Each group needs a name of up to 36 characters.");
      check(Array.isArray(g.channels)&&used(g),
        "Keep at least one channel in “"+g.name+"”.");
      const seen=new Set();
      const channels=g.channels.map((c,i)=>{
        if(c===null) return null;
        check(typeof c?.name==="string" && c.name.length<=40 && Number.isInteger(c.hz) &&
          c.hz>=25000000 && c.hz<=1750000000 && ["AM","NFM","WFM","DAB","RF"].includes(c.mode),
          "Check the name, frequency and mode in "+g.name+", slot "+(i+1)+".");
        check(c.sid===undefined || (c.mode==="DAB" && Number.isInteger(c.sid) && c.sid>=1 && c.sid<=65535),
          "Invalid DAB station ID.");
        const key=stationKey(c);
        check(!seen.has(key),"Duplicate station or frequency in "+g.name+".");
        seen.add(key);
        const item={name:c.name.trim(),hz:c.hz,mode:c.mode,star:c.star===true};
        if(c.sid) item.sid=c.sid;
        if(Array.isArray(c.quick) && c.quick.length) item.quick=c.quick.slice();
        return item;
      });
      // A station keeps its selection, favourite and shortcuts when a new
      // discovery or rename moves it to a different place in the list.
      const current=Number.isInteger(g.selected) ? channels[g.selected-1] : null;
      if(g.name.trim()===titleDab && channels.every(c=>!c || c.mode==="DAB"))
        channels.sort(compareDab);
      while(!channels.at(-1)) channels.pop();
      return {name:g.name.trim(),channels,selected:current?channels.indexOf(current)+1:channels.findIndex(Boolean)+1,
        favOnly:g.favOnly===true && channels.some(c=>c?.star)};
    });
  }
  // Build a new snapshot so cancelling or a failed save never alters a preset.
  function addDirect(groups,index,newName,position,channel) {
    const updated=structuredClone(groups);
    if(index===updated.length) {
      const name=newName.trim();
      check(name && !updated.some(g=>g.name.toLowerCase()===name.toLowerCase()),
        "Choose a unique group name.");
      updated.push(empty(name));
    }
    const g=updated[index];
    const match=g.channels.findIndex(c=>c && stationKey(c)===stationKey(channel));
    check(match<0,"This frequency is already saved as preset "+(match+1)+" in this group.");
    check(validSlot(position) && !g.channels[position],"Choose an empty preset number.");
    put(g,position,{...channel,star:false});
    g.selected=position+1;
    g.favOnly=false;
    return validate(updated);
  }
  function restore(saved) {
    if(saved.groups) return validate(saved.groups);
    return [{name:"PMR446",selected:saved.channel||5,favOnly:!!saved.onlyFavourites,
      channels:Array.from({length:16},(_,i)=>({name:"",hz:446006250+i*12500,mode:"NFM",
        star:Array.isArray(saved.stars)&&saved.stars.includes(i+1)}))}];
  }
  function unique(name,list) {
    let result=name;
    for(let i=2;list.some(g=>g.name.toLowerCase()===result.toLowerCase());i++)
      result=name.slice(0,36-String(i).length-1)+" "+i;
    return result;
  }
  function csvRows(text) {
    const rows=[];
    let row=[], field="", quoted=false;
    for(let i=0;i<=text.length;i++) {
      const c=text[i]??"\n";
      if(c==='"') {
        if(quoted&&text[i+1]==='"') {field+='"';i++;}
        else quoted=!quoted;
      } else if(!quoted && (c==="," || c==="\n" || c==="\r")) {
        row.push(field.trim()); field="";
        if(c!==",") {
          if(row.some(Boolean)) rows.push(row);
          row=[];
        }
      } else field+=c;
    }
    check(!quoted && rows.length>1,"Check the CSV quotes and include at least one channel.");
    return rows;
  }
  function fromCSV(text) {
    const rows=csvRows(text);
    const header=rows.shift().map(v=>v.toLowerCase().replace(/[^a-z]/g,""));
    const find=(...names)=>header.findIndex(k=>names.includes(k));
    const freq=find("mhz","frequencymhz","frequency"),group=find("group","bank"),slot=find("preset","slot","presetnumber","channelnumber"),
      name=find("name","channelname"),mode=find("mode","modulation"),star=find("favourite","favorite"),sid=find("serviceid","sid");
    check(freq>=0,"The CSV needs an MHz column.");
    const map=new Map();
    for(const row of rows) {
      const title=(row[group]||"Imported").replace(/^'(?=[=+@-])/,"");
      if(!map.has(title)) map.set(title,empty(title));
      const dest=map.get(title);
      const position=row[slot]?Number(row[slot])-1:nextFree(dest);
      check(validSlot(position)&&!dest.channels[position],
        "Use a different preset number from 1 to 100000 for each channel in "+title+".");
      put(dest,position,{name:(row[name]||"").replace(/^'(?=[=+@-])/,""),
        ...(row[sid]?{sid:Number(row[sid])}:{}),hz:frequency(row[freq]),mode:(row[mode]||"NFM").toUpperCase(),
        star:/^(yes|1|true|y|★)$/i.test(row[star])});
    }
    return validate([...map.values()]);
  }
  function asCSV(groups) {
    const quote=x=>'"'+String(x).replace(/^[=+@-]/,"'$&").replaceAll('"','""')+'"';
    const rows=groups.flatMap(g=>g.channels.map((c,i)=>c && [g.name,i+1,c.name,mhz(c.hz),c.mode,c.star?"Yes":"No",c.sid||""].map(quote).join(",")).filter(Boolean));
    return "\uFEFFGroup,Preset,Name,MHz,Mode,Favourite,ServiceID\r\n"+rows.join("\r\n");
  }
  let draft=[],index=0,edit=-1,operation="",commit;
  const current=()=>draft[index];
  function say(message="",error=false) {
    el("notice").textContent=message;
    el("notice").classList.toggle("error",error);
  }
  function handle(fn) {
    return async event=>{
      event.preventDefault();
      say();
      try {await fn(event)} catch(e) {say(e.message,true)}
    };
  }
  function channelForm(i=-1) {
    edit=i;
    const c=current().channels[i];
    form.hidden=false;
    el("slot").value=c?i+1:nextFree(current())+1;
    el("presetName").value=c?.name||"";
    el("mhz").value=c?mhz(c.hz):"";
    el("modulation").value=c?.mode||(current().name==="UK FM Radio"?"WFM":"NFM");
    el("backChannel").hidden=!c;
    el("channelTask").textContent=c?"Edit channel":"Add channel";
    el("storeChannel").textContent=c?"Update channel":"Add channel";
    const copy=el("copyTo");
    copy.hidden=!c || draft.length<2;
    copy.replaceChildren(new Option("Copy to group…",""));
    draft.forEach((g,target)=>{
      if(target===index) return;
      const option=new Option(g.name,target);
      copy.append(option);
    });
  }
  function finishChannel() {
    const g=current(), name=el("presetName").value.trim(), mode=el("modulation").value;
    const hz=frequency(el("mhz").value);
    const position=Number(el("slot").value)-1;
    check(validSlot(position) && (position===edit||!g.channels[position]),"Choose an empty preset.");
    const original=g.channels[edit];
    const value={name,hz,mode,star:original?.star||false};
    if(mode==="DAB" && original?.sid && original.hz===hz) value.sid=original.sid;
    const duplicate=c=>c && stationKey(c)===stationKey(value);
    check(!g.channels.some((c,i)=>i!==edit && duplicate(c)),"That station is already in this group.");
    if(edit>=0) {
      if(el("copyTo").value!=="") {
        const destination=draft[Number(el("copyTo").value)];
        check(!destination.channels.some(duplicate),
          "Choose a group with a free slot and no matching frequency.");
        put(destination,destination.channels[position]?nextFree(destination):position,{...value});
      }
      if(g.channels[edit]?.quick) value.quick=g.channels[edit].quick;
      put(g,edit,null);
      if(g.selected===edit+1) g.selected=position+1;
    }
    if(!used(g)) g.selected=position+1;
    put(g,position,value);
  }
  function stage() {
    if(!form.hidden && (edit>=0 || el("mhz").value || el("presetName").value.trim())) {
      finishChannel();
      render();
    }
  }
  function render() {
    menu.replaceChildren(...draft.map((g,i)=>new Option(g.name,i)));
    menu.value=index;
    el("selectGroup").hidden=el("channelSection").hidden=!!operation;
    el("groupForm").hidden=!operation;
    el("newGroup").disabled=!!operation;
    el("useGroup").disabled=!!operation;
    el("removeGroup").disabled=draft.length===1;
    const g=current();
    channelForm();
    const info=el("groupInfo");
    const mode=g.channels.find(Boolean)?.mode;
    const hints=mode==="RF"?"Signal strength only in 500 kHz slices. No service identification or encrypted audio.":
      mode==="DAB"?"Scroll through stations with the thumbwheel. Scan DAB finds and saves stations automatically.":
      g.name==="UK FM Radio"?"Find local searches the entire FM band and adds stations here. Saved names and favourites stay in place.":
      g.name.startsWith("UK Emergency")?"Distress and safety frequencies.":
      g.name.startsWith("UK Military")?"Published air distress channel only.":
      g.name.startsWith("UK Land")?"One 12.5 kHz channel centred on 86.31250 MHz.":
      g.name.startsWith("UK PMSE")?"Programme making and special events. Assignments vary.":"";
    info.textContent=(hints?hints+" ":"")+"Only listen to broadcasts or communications you’re authorised to receive.";
    el("counter").textContent=used(g)+" presets";
    const rows=el("groupRows");
    rows.replaceChildren();
    g.channels.forEach((c,i)=>{
      if(!c) return;
      const item=document.createElement("div");
      item.className="item";
      item.innerHTML='<span class="number"></span><div><strong></strong><small></small></div><button>Edit</button><button class="plain danger">Remove</button>';
      item.querySelector(".number").textContent=String(i+1).padStart(2,"0");
      item.querySelector("strong").textContent=(c.star?"★ ":"")+(c.name||label(i));
      item.querySelector("small").textContent=mhz(c.hz)+" MHz · "+c.mode;
      const [change,remove]=item.querySelectorAll("button");
      change.onclick=handle(()=>{
        stage();
        channelForm(i);
        panel.querySelector(".prefsScroll").scrollTop=0;
        el("presetName").focus();
      });
      remove.onclick=handle(()=>{
        if(edit!==i) stage();
        put(g,i,null);
        if(g.selected===i+1) g.selected=g.channels.findIndex(Boolean)+1 || 1;
        render();
        say("Channel removed. Cancel discards all pending changes.");
      });
      rows.append(item);
    });
  }
  function groupForm(action) {
    stage();
    operation=action;
    render();
    el("groupPrompt").textContent=action==="rename"?"Group name":"New group name";
    el("groupName").value=action==="new"?"":action==="copy"?unique(current().name,draft):current().name;
    el("confirmGroup").textContent=action==="rename"?"Rename":"Create group";
    el("groupName").focus();
    el("groupName").select();
  }
  el("newGroup").onclick=handle(()=>groupForm("new"));
  el("duplicate").onclick=handle(()=>groupForm("copy"));
  el("renameGroup").onclick=handle(()=>groupForm("rename"));
  el("backGroup").onclick=handle(()=>{operation="";render()});
  el("groupForm").onsubmit=handle(()=>{
    const name=el("groupName").value.trim();
    check(name && !draft.some((g,i)=>(i!==index||operation!=="rename") &&
      g.name.toLowerCase()===name.toLowerCase()),"Choose a unique group name.");
    if(operation==="rename") current().name=name;
    else {
      draft.push(operation==="copy"?{...withoutQuick(structuredClone(current())),name}:empty(name));
      index=draft.length-1;
    }
    operation="";
    render();
    if(!form.hidden) el("presetName").focus();
  });
  el("removeGroup").onclick=handle(()=>{
    draft.splice(index,1);
    index=Math.min(index,draft.length-1);
    render();
    say("Group removed. Cancel discards all pending changes.");
  });
  menu.onchange=handle(()=>{
    const target=Number(menu.value);
    menu.value=index;
    stage();
    index=target;
    render();
  });
  el("channelForm").onsubmit=handle(()=>{
    const adding=edit<0;
    finishChannel();
    render();
    if(adding) el("groupRows").scrollTop=el("groupRows").scrollHeight;
    if(!form.hidden && adding) el("presetName").focus();
    say(adding?"Channel added. Save & use to listen.":"Channel updated.");
  });
  el("backChannel").onclick=handle(()=>channelForm());
  el("dismiss").onclick=()=>panel.close();
  function mergeDab(groups,channels) {
    // Use the broadcast service ID to recognise simulcasts and keep the
    // strongest copy. Never discard a saved station on a weak reception day.
    const result=structuredClone(groups);
    const legacy=g=>/^(UK DAB Radio(?: · Signal only)?|Local DAB(?: \d+)?)$/i.test(g.name)
      && g.channels.every(c=>!c || c.mode==="DAB");
    const banks=result.filter(legacy);
    const entries=new Map();
    const carry=[];
    let selected;
    for(const g of banks) {
      const current=g.channels[g.selected-1];
      if(g.name===titleDab) selected=current;
      for(const c of g.channels) {
        if(!c) continue;
        if(!c.sid) {if(c.star||c.quick) carry.push(c);continue}
        const old=entries.get(c.sid);
        if(old) {
          old.star ||= c.star;
          if(c.quick) old.quick=[...(old.quick||[]),...c.quick];
        } else entries.set(c.sid,c);
      }
    }
    for(const c of channels) {
      const saved=entries.get(c.sid);
      if(saved) {
        saved.hz=c.hz;
        if(!saved.name) saved.name=c.name;
      } else entries.set(c.sid,{...c,star:false});
    }
    const stations=[...entries.values()];
    for(const c of carry) {
      const dest=stations.find(item=>item.hz===c.hz);
      if(!dest) {stations.push(c);continue}
      dest.star ||= c.star;
      if(c.quick) dest.quick=[...(dest.quick||[]),...c.quick];
    }
    const index=banks.length?result.indexOf(banks[0]):result.length;
    const updated=result.filter(g=>!legacy(g));
    const pos=stations.findIndex(c=>selected?.sid?c.sid===selected.sid:c.hz===selected?.hz);
    updated.splice(index,0,{name:titleDab,channels:stations,selected:pos+1,favOnly:false});
    return {groups:validate(updated),index};
  }
  function findLocal() {
    Search.open(true,draft,index,async(channels,title,isFM)=>{
      if(title==="UK DAB Radio") {
        const merged=mergeDab(draft,channels);
        await commit(merged.groups,merged.index);
        return;
      }
      const target=isFM?draft.findIndex(g=>g.name.toLowerCase()===title.toLowerCase()):-1;
      if(target>=0) {
        const g=structuredClone(draft[target]);
        const first=g.channels[0];
        if(!first?.quick && first?.hz===87500000 && first.name==="Band start" && !first.star && first.mode==="WFM")
          put(g,0,null);
        for(const c of channels) {
          const old=g.channels.find(item=>item?.hz===c.hz);
          if(old) {
            if(!old.name || old.name===(c.hz/1e6).toFixed(1)+" FM") old.name=c.name;
            continue;
          }
          const free=nextFree(g);
          put(g,free,c);
        }
        draft[target]=g;
        index=target;
      } else {
        draft.push({...empty(unique(title,draft)),channels});
        index=draft.length-1;
      }
      render();
      panel.showModal();
      panel.querySelector(".prefsScroll").scrollTop=0;
      say(isFM?"UK FM Radio updated. Save & use to keep your stations.":"Local group added. Save & use to keep it.");
    });
  }
  el("useGroup").onclick=handle(async()=>{
    stage();
    el("useGroup").disabled=true;
    try {
      await commit(validate(draft),index);
      panel.close();
    } finally {el("useGroup").disabled=false}
  });
  el("loadFile").onclick=()=>el("presetFile").click();
  el("presetFile").onchange=handle(async event=>{
    const file=event.target.files[0];
    event.target.value="";
    if(!file) return;
    check(file.size<=1024*1024,"Choose a file smaller than 1 MB.");
    const text=(await file.text()).replace(/^\uFEFF/,"");
    const incoming=/\.csv$/i.test(file.name)?fromCSV(text):validate(JSON.parse(text).groups);
    stage();
    index=draft.length;
    const assigned=new Set(draft.flatMap(g=>g.channels.flatMap(c=>c?.quick||[])));
    for(const g of incoming) {
      for(const c of g.channels) if(c?.quick) {
        c.quick=c.quick.filter(key=>!assigned.has(key));
        c.quick.forEach(key=>assigned.add(key));
      }
      g.name=unique(g.name,draft);draft.push(g);
    }
    operation="";
    render();
    say("Imported "+incoming.length+" group(s). Save to keep them.");
  });
  function download(csv) {
    stage();
    const groups=validate(draft);
    const data=csv?asCSV(groups):JSON.stringify({version:2,groups},null,2);
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([data],{type:csv?"text/csv":"application/json"}));
    link.download="Easy-SDR-presets."+(csv?"csv":"json");
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),10000);
  }
  el("downloadJson").onclick=handle(()=>download(false));
  el("downloadCsv").onclick=handle(()=>download(true));
  function open(groups,active,callback,slot,local=false) {
    draft=structuredClone(groups);index=active;commit=callback;operation="";
    panel.querySelector("details").open=false;
    say();
    if(local) {findLocal();return}
    render();
    if(slot && !current().channels[slot-1]) el("slot").value=slot;
    panel.showModal();panel.querySelector(".prefsScroll").scrollTop=0;el("groupRows").scrollTop=0;
  }
  return {restore,open,validate,frequency,nextFree,addDirect,mergeDab,stationNames};
})();
