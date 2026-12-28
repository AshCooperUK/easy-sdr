"use strict";

// Blocks from the receiver are 800 mono samples at 25 kHz. Use the selected
// channels before speaker gain. Hold short gaps, discard the final silence.
class Conversation {
  constructor(begin) {
    this.begin=begin;
    this.end();
  }
  end() {
    this.file?.finish();
    this.file=null;
    this.pending=[];
    this.channel="";
  }
  push(channel,pcm) {
    if(channel!==this.channel) {
      this.end();
      this.channel=channel;
    }
    let power=0;
    if(pcm) for(let i=0;i<pcm.length;i++) power+=pcm[i]*pcm[i];
    if(power<800*100*100) { // about -50 dBFS
      if(!this.file) this.pending=[];
      else if(this.pending.push(pcm?.slice() || new Int16Array(800))>=94) this.end();
      return;
    }
    if(!this.file) {
      // Require three consecutive blocks to reject clicks. Keep the onset.
      if(!this.pending.length) this.started=new Date();
      if(this.pending.length<2) {this.pending.push(pcm.slice());return}
      this.file=this.begin(this.started);
    }
    for(const frame of this.pending) this.file?.write(frame);
    this.pending.length=0;
    this.file?.write(pcm);
  }
}

// Keep local downloads independent of whichever channel has speaker focus.
class ConversationBank {
  constructor(begin) {
    this.begin=begin;
    this.calls=new Map();
  }
  get capturing() {
    for(const call of this.calls.values()) if(call.file) return true;
    return false;
  }
  finish(keep) {
    for(const [hz,call] of this.calls) if(!keep?.has(hz)) {
      this.calls.delete(hz);
      call.end();
    }
  }
  feed(channel,sid,pcm) {
    const hz=channel.hz;
    if(!pcm && !this.calls.has(hz)) return;
    if(!this.calls.has(hz)) this.calls.set(hz,new Conversation(start=>this.begin(hz,start)));
    const call=this.calls.get(hz);
    call.push(hz+"/"+channel.mode+"/"+(channel.sid||sid||0),pcm);
    if(!call.file && !call.pending.length) this.calls.delete(hz);
  }
  single(channel,sid,pcm) {
    this.finish(new Set([channel.hz]));
    this.feed(channel,sid,pcm);
  }
  parallel(channels,numbers,frame,slots,gates,skip) {
    const raw=new Uint8Array(frame,slots,slots);
    let offset=slots*42;
    const base=Math.floor((numbers[0]-1)/40)*40;
    for(const n of numbers) {
      const i=n-base-1, channel=channels[n-1];
      if(n===skip) {
        this.calls.get(channel.hz)?.end();
        this.calls.delete(channel.hz);
      } else {
        this.feed(channel,0,raw[i] && gates[n-1]?new Int16Array(frame,offset,800):null);
      }
      // Include audio hidden by local squelch when finding the next block.
      if(raw[i]) offset+=1600;
    }
  }
}

function recordingTime(date) {
  const two=n=>String(n).padStart(2,"0");
  return date.getFullYear()+"-"+two(date.getMonth()+1)+"-"+two(date.getDate())+
    "T"+two(date.getHours())+":"+two(date.getMinutes())+":"+two(date.getSeconds());
}

function downloadRecording(info,blob) {
  const a=document.createElement("a");
  a.href=URL.createObjectURL(blob);
  a.download=info.name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}

function recordClip(hz,started,notify,failed) {
  const ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/record");
  ws.binaryType="blob";
  const queue=[],parts=[];
  let info,done=false;
  function fail(){
    if(done) return;
    done=true;
    ws.close();
    failed("Recording stopped. Check the connection and available disk space.");
  }
  function send(data) {
    if(done) return;
    if(ws.readyState===WebSocket.CONNECTING && queue.length<200) queue.push(data);
    else if(ws.readyState===WebSocket.OPEN && ws.bufferedAmount<512000) ws.send(data);
    else fail();
  }
  ws.onopen=()=>{
    ws.send(JSON.stringify({hz,remote:false,started:recordingTime(started)}));
    for(const data of queue) send(data);
    queue.length=0;
  };
  ws.onclose=fail;
  ws.onmessage=({data})=>{
    if(done) return;
    if(typeof data!=="string") {parts.push(data);return}
    if(data==="error") {fail();return}
    if(data!=="done") {info=JSON.parse(data);return}
    if(!info || !parts.length) {fail();return}
    done=true;
    ws.close();
    const blob=new Blob(parts,{type:"audio/mpeg"});
    downloadRecording(info,blob);
    notify("Download requested · "+info.name);
  };
  return {write:send,finish:()=>send("stop")};
}

function radioRecorder(host) {
  const key="easy-sdr-record-remote";
  let remote=false,armed=false,noticeTimer;
  try {remote=localStorage.getItem(key)==="true"} catch {}
  const toggle=document.createElement("button");
  toggle.id="record";
  toggle.textContent="Record";
  const line=document.querySelector(".radio .screen .detail");
  const tuning=document.createElement("div");
  tuning.className="tuningLine";
  tuning.append(...line.children);
  line.append(tuning,toggle);
  const notice=document.createElement("div");
  notice.id="recordNotice";
  notice.setAttribute("role","status");
  notice.hidden=true;
  document.body.append(notice);
  const mode=document.getElementById("remoteRecord");
  function notify(text,error=false) {
    clearTimeout(noticeTimer);
    notice.textContent=text;
    notice.classList.toggle("error",error);
    notice.hidden=!text;
    if(text) noticeTimer=setTimeout(()=>notice.hidden=true,error?12000:4000);
  }
  let control,state,version=null,waiting=false,previousSave;
  const calls=new ConversationBank((hz,start)=>recordClip(hz,start,notify,message=>{
    stop();
    notify(message,true);
  }));
  // The receiver owns Remote from the first block, even while listening
  // in this tab. Reconnecting is read-only until the user operates a control.
  function connectControl(){
    const ws=control=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+host+"/remote-record");
    ws.onclose=()=>{
      version=null;
      if(state?.active) notify("Checking remote recording…",true);
      setTimeout(connectControl,2500);
    };
    ws.onmessage=event=>{
      const next=JSON.parse(event.data);
      if(version!==null && next.version<version && !next.error) return;
      const wasActive=state?.active;
      version=next.version;
      waiting=false;
      state=next;
      if(next.active) {
        if(armed) stop();
        followRecording(next);
      } else if(wasActive) {
        resumeRadio();
      }
      if(next.error) notify(next.error,true);
      else if(next.active && wasActive===false)
        notify(next.scanning?"Remote scan armed · You can close this tab.":"Remote recording armed on this channel · You can close this tab.");
      else if(next.saved && previousSave!==undefined && next.saved!==previousSave)
        notify("Saved on server · "+next.saved);
      previousSave=next.saved;
      paint();
    };
  }
  function command(action,skip) {
    if(control.readyState!==WebSocket.OPEN || version===null) {
      notify("Receiver unavailable. Reconnect before changing remote recording.",true);
      return false;
    }
    const selection=action==="set"?recordingSelection(skip):{};
    if(!selection) {
      if(state?.active) command("stop");
      notify("Choose a radio channel with audio first.",true);
      return false;
    }
    control.send(JSON.stringify({...selection,action,version:version++}));
    waiting=true;
    return true;
  }
  function paint() {
    const on=armed || !!state?.active;
    const capturing=!!(calls.capturing || state?.recording);
    toggle.disabled=!state?.active && !powered;
    toggle.setAttribute("aria-pressed",String(on));
    toggle.classList.toggle("capturing",capturing);
    toggle.title=(on?(capturing?"Recording":"Waiting for audio"):"Record conversations")+
      " · "+(remote || state?.active?"Remote":"Local");
    toggle.setAttribute("aria-label",on?"Record · "+toggle.title:toggle.title);
  }
  function finish() {calls.finish();paint()}
  function stop() {armed=false;finish()}
  toggle.onclick=()=>{
    if(waiting) return;
    if(state?.active) {command("stop");return}
    if(armed) {stop();return}
    if(remote) {command("set");return}
    if(toggle.disabled) return;
    armed=true;
    paint();
  };
  function preview(server) {
    mode.setAttribute("aria-checked",String(server));
    document.getElementById("recordHint").textContent=server?
      "The receiver scans and saves MP3s even after you close the browser. Press Record again or power off to stop.":
      "Each MP3 goes to browser downloads. Allow multiple downloads if prompted.";
  }
  mode.onclick=()=>preview(mode.getAttribute("aria-checked")!=="true");
  window.addEventListener("pagehide",stop);
  connectControl();
  paint();
  return {
    get armed(){return armed || !!state?.active},
    get running(){return !!state?.active},
    update(skip){if(state?.active && powered) command("set",skip)},
    restore(){if(state?.active && !waiting) followRecording(state)},
    release(){if(state?.active || waiting) command("stop")},
    edit(){preview(remote || state?.active)},
    save(){
      const server=mode.getAttribute("aria-checked")==="true";
      if(server!==remote) finish();
      if(!server && state?.active) command("stop");
      else if(server && armed && command("set")) stop();
      else if(server && state?.active && powered) command("set");
      remote=server;
      try {localStorage.setItem(key,String(remote))} catch {}
      paint();
    },
    power(on){if(!on) stop();else paint()},
    finish,
    push(channel,sid,pcm) {
      if(!armed) return;
      const before=calls.capturing;
      calls.single(channel,sid,pcm);
      if(before!==calls.capturing) paint();
    },
    parallel(channels,numbers,frame,slots,gates,skip) {
      if(!armed) return;
      const before=calls.capturing;
      calls.parallel(channels,numbers,frame,slots,gates,skip);
      if(before!==calls.capturing) paint();
    }
  };
}
