// Pipe a library snapshot on stdin. No changes to saved groups or device state.
"use strict";
const vm=require("node:vm"),fs=require("node:fs"),assert=require("node:assert/strict");
const read=n=>fs.readFileSync(__dirname+"/"+n,"utf8");
const live=read("live.js"),search=read("search.js");
const section=(s,a,b)=>s.slice(s.indexOf(a),s.indexOf(b,s.indexOf(a)));
const groups=JSON.parse(fs.readFileSync(0,"utf8")).groups;
for(const bank of groups) {
  const ctx={bank};
  vm.runInNewContext(`
    const Search=(()=>{`+section(search,"const type=c","function dabGrid")+`
      return {windows};
    })();
    `+section(live,'const populated=','let all=')+`
    const all=populated(bank),slots=capacity(bank),group=()=>all,bankIndex=0,
      survey=null,scanning=true,paused=false,onlyFavourites=false,tour=null,
      manual=null,autoFine=true,supportsFine=m=>["NFM","AM","WFM"].includes(m),
      manualGain=null,squelch={valueAsNumber:12},dabChoices=new Map(),
      flush=()=>{},refresh=()=>{},connected=true;
    `+section(live,'const blockStart=','function buildPlans')+`
    const plans=channelPlans(bank,all);
    let selected=all[0],desired=plans[selected],locked=false,nextStep=0;
    const tuneWindow=()=>{desired=plans[selected]};
    `+section(live,'function advanceBroadcast','function scan(t)')+
      section(live,'function recordingSelection','function followRecording')+`
    this.dwell=()=>[selected,parallelChannels()||[selected]];
    this.next=()=>advanceBroadcast(0);
    this.all=all;`,ctx);
  if(!ctx.all.every(n=>["AM","NFM","WFM"].includes(bank.channels[n-1].mode))) continue;
  const list=ctx.recordingSelection().windows,seen=[];
  for(const window of list){
    const [selected,numbers]=ctx.dwell();
    assert.deepEqual([...numbers],[...window.numbers]);
    const plan=JSON.parse(window.plan),active=plan.filter(Boolean);
    assert.equal(active.length,numbers.length);
    for(const n of numbers) assert.equal(plan[(n-1)%40][0],bank.channels[n-1].hz);
    const sorted=active.map(c=>c[0]).sort((a,b)=>a-b);
    const wide=active[0][1]==='WFM';
    assert.ok(sorted.at(-1)-sorted[0]<=(wide?400000:440000));
    if(wide) assert.ok(sorted.slice(1).every((v,i)=>v-sorted[i]>=200000));
    seen.push(...numbers);
    ctx.next();
  }
  assert.deepEqual(seen.sort((a,b)=>a-b),Array.from(ctx.all));
  const sizes=list.map(w=>w.numbers.length);
  console.log(bank.name,seen.length,"channels",list.length,"windows",Math.max(...sizes),"max simultaneous");
}
