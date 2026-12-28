// Exercise the shipped scan, squelch and local clip code, with no live microphone.
"use strict";
const vm=require("node:vm"),fs=require("node:fs"),assert=require("node:assert/strict");
const read=n=>fs.readFileSync(__dirname+"/"+n,"utf8");
const live=read("live.js"),search=read("search.js");
function part(s,a,b) {
  const x=s.indexOf(a),y=s.indexOf(b,x);
  assert.ok(x>=0 && y>x,a);
  return s.slice(x,y);
}
const channels=process.env.TEST_BANK ? JSON.parse(process.env.TEST_BANK) :
    Array.from({length:16},(_,i)=>({hz:446006250+i*12500,mode:"NFM"}));
const count=channels.length,last=count-1;
const ctx={channels,Int16Array,Uint8Array,Date,WebSocket:class extends WebSocket { constructor(url){super(url,{headers:{Origin:"http://127.0.0.1:8080"}})} },Blob,
  location:{host:"127.0.0.1:8080",protocol:"http:"},
  document:{body:{append(){}},createElement(){return {click(){downloads.set(this.download,this.href)},remove(){}}}},
  URL:{createObjectURL(blob){return blob}},setTimeout(){}};
const downloads=new Map();
vm.runInNewContext(read("recording.js")+`
this.ConversationBank=ConversationBank;
const Search=(()=>{
`+part(search,'const type=c','function dabGrid')+`
return {windows};
})();
const all=channels.map((_,i)=>i+1), slots=channels.length, bank={channels,name:'UK PMR446'},group=()=>all;
let autoFine=false,scanning=true,paused=false,tour=null,manual=null,onlyFavourites=false,
    selected=1,locked=false,nextStep=260,waitUntil=0,acquiredAt=0,skipUntil=0,skipChannel=0;
const gates=new Uint8Array(slots),levels=new Uint8Array(slots),confirmed=new Uint8Array(slots),
squelch={valueAsNumber:12},recorder={armed:true},flush=()=>{},capacity=()=>slots;
`+part(live,'const blockStart=','function buildPlans')+`
const plans=channelPlans(bank,all),desired=plans[1];
`+part(live,'function parallelChannels','byId("scan").onclick')+
part(live,'function detect(frame)','const editor=')+
part(live,'function recordingSelection','function followRecording')+`
const bankIndex=0,manualGain=null,survey=null;
this.state=()=>[selected,locked,parallelChannels()];
`,ctx);
assert.equal(ctx.recordingSelection().windows.length,1);
assert.equal(ctx.recordingSelection().windows[0].numbers.length,count);
assert.equal(ctx.state()[2].length,count);
const numbers=channels.map((_,i)=>i+1);
function packet(on,weak=[]) {
  const buf=new ArrayBuffer(count*43+1600*on.length);
  let offset=count*42;
  for(const i of on) {
    new Uint8Array(buf)[count+i]=1;
    new Int16Array(buf,offset,800).fill(500+i);
    new Uint8Array(buf)[buf.byteLength-count+i]=weak.includes(i)?14:52;
    offset+=1600;
  }
  return buf;
}
let clock=0;
function feed(calls,frames,on,weak=[]) {
  const frame=packet(on,weak);
  for(let i=0;i<frames;i++){
    ctx.detect(frame);
    ctx.scan(clock+=32);
    calls.parallel(channels,numbers,frame,count,vm.runInNewContext("gates",ctx),0);
  }
}
const files=[];
const calls=new ctx.ConversationBank(hz=>{
  const f={hz,frames:[],write(buf){this.frames.push(buf[0])},finish(){this.done=true}};
  files.push(f);
  return f;
});
feed(calls,5,[0,1,last],[1]);
assert.equal(ctx.state()[0],1);
feed(calls,94,[last]);
assert.equal(ctx.state()[0],count);
assert.equal(files.length,2);
assert.equal(files[0].done,true);
assert.ok(!files[1].done);
assert.deepEqual(files[0].frames,Array(5).fill(500));
assert.deepEqual(files[1].frames,Array(99).fill(500+last));
feed(calls,95,[]);
assert.equal(calls.capturing,false);
for(const flag of ["paused","onlyFavourites","manual","tour"]) {
  assert.equal(vm.runInNewContext(flag+"=true;!!parallelChannels()",ctx),false);
  vm.runInNewContext(flag+"=false",ctx);
}
// Second block of a sparse group, with a locally suppressed middle channel.
const sparse=Array(80).fill(null),globalGates=new Uint8Array(80),hits=[];
const sparseFrame=new ArrayBuffer(40*43+3*1600);
for(const [j,n] of [42,57,80].entries()){
  sparse[n-1]=channels[j];
  globalGates[n-1]=Number(j!==1);
  new Uint8Array(sparseFrame)[40+n-41]=1;
  new Int16Array(sparseFrame,40*42+j*1600,800).fill(1000+j);
}
const sparseCalls=new ctx.ConversationBank(hz=>({write(buf){hits.push([hz,buf[0]])},finish(){}}));
for(let i=0;i<3;i++) sparseCalls.parallel(sparse,[42,57,80],sparseFrame,40,globalGates,0);
assert.equal(hits.length,6);
assert.deepEqual(hits[5],[channels[2].hz,1002]);
console.log("One receiver plan, overlapping local calls, squelch and speaker handover passed");
if(process.env.TEST_ENCODER) {
  const timer=setTimeout(()=>{console.error("Missing downloads",downloads.size);process.exit(1)},16000);
  const bank=new ctx.ConversationBank((hz,start)=>ctx.recordClip(hz,start,()=>{
    if(downloads.size===count){
      for(const {hz} of channels) {
        const key=[...downloads.keys()].find(k=>k.startsWith(hz/1e6+" MHz - ")&&k.endsWith(".mp3"));
        assert.ok(key && downloads.get(key).size>1000);
      }
      clearTimeout(timer);
      console.log(count+" local MP3 downloads received through /record");
    }
  },assert.fail));
  feed(bank,12,numbers.map(n=>n-1));
  feed(bank,94,[]);
}
