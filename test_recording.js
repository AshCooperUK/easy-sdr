// Exercise segmentation and file delivery without a tuner or microphone.
"use strict";
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const context={Int16Array,Date};
vm.runInNewContext(fs.readFileSync(__dirname+"/recording.js","utf8")+
  "\nthis.Conversation=Conversation;",context);
const files=[];
const gate=new context.Conversation(()=>{
  const file={frames:[],write(f){this.frames.push(f[0])},finish(){this.closed=true}};
  files.push(file);
  return file;
});
function feed(count,level,channel="first") {
  const buffer=level===null?null:new Int16Array(800).fill(level);
  for(let i=0;i<count;i++) gate.push(channel,buffer);
}
feed(200,0);
feed(1,300);
feed(5,null);
feed(20,40);
assert.equal(files.length,0);
feed(10,800);
feed(40,null);
feed(10,600);
feed(93,0);
assert.equal(files.length,1);
assert.ok(!files[0].closed);
feed(1,null);
assert.ok(files[0].closed);
assert.deepEqual(files[0].frames,[...Array(10).fill(800),...Array(40).fill(0),...Array(10).fill(600)]);
feed(3,400);
feed(4,500,"next");
assert.ok(files[1].closed);
assert.equal(files.length,3);
assert.deepEqual(files[2].frames,[500,500,500,500]);
gate.end();
assert.ok(files[2].closed);
assert.equal(context.recordingTime(new Date(2026,11,27,1,23,45)),"2026-12-27T01:23:45");

const downloads=[];
let ws;
context.location={host:"localhost"};
context.WebSocket=class {
  static OPEN=1;
  constructor(){ws=this;this.readyState=1;this.bufferedAmount=0}
  send(message){if(typeof message==="string" && message!=="stop")assert.equal(JSON.parse(message).remote,false)}
  close(){}
};
context.document={body:{append(){}},createElement(tag){
  assert.equal(tag,"a");
  return {click(){downloads.push(this.download)},remove(){}};
}};
context.URL={createObjectURL(blob){assert.equal(blob.type,"audio/mpeg");return "blob:recording"}};
context.Blob=Blob;
context.setTimeout=()=>{};
for(const name of ["call1.mp3","call2.mp3"]) {
  const clip=context.recordClip(446006250,new Date(),()=>{},assert.fail);
  ws.onopen();
  ws.onmessage({data:JSON.stringify({name})});
  ws.onmessage({data:new Blob(["test"])});
  clip.finish();
  assert.ok(!downloads.includes(name));
  ws.onmessage({data:"done"});
  ws.onclose();
}
assert.deepEqual(downloads,["call1.mp3","call2.mp3"]);
console.log("Silence, onset, pauses, rearming, retuning, timestamps and automatic downloads passed.");
