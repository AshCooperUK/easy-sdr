// Run with node test_player.js. Feed the actual worklet deterministic PCM
// without opening a speaker, touching the dongle or recording broadcasts.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function makePlayer(sampleRate) {
  let Player;
  vm.runInNewContext(fs.readFileSync(__dirname+"/player.js","utf8"), {
    AudioWorkletProcessor: class { constructor(){ this.port={}; } },
    registerProcessor: (_,cls)=>{Player=cls}, sampleRate
  });
  return new Player();
}

for(const rate of [44100,48000]) {
  const player=makePlayer(rate);
  let nextPacket=0, packet=0, previous=0, maxJump=0, gaps=0;
  const output=new Float32Array(128);
  for(let base=0;base<rate*60;base+=128) {
    const time=base/rate;
    while(time>=nextPacket) {
      const pcm=new Int16Array(800);
      for(let j=0;j<800;j++)
        pcm[j]=Math.round(16000*Math.cos(2*Math.PI*731*(packet*800+j)/25000));
      player.port.onmessage({data:pcm});
      packet++;
      // Slow receiver clock, uneven delivery, and occasional 55 ms stalls.
      nextPacket=packet*.03201+.008*Math.sin(packet*1.7)+(packet%37===0?.055:0);
    }
    output.fill(0);
    player.process([],[[output]]);
    if(time>.25 && !output.some(Boolean)) gaps++;
    for(const x of output) {
      maxJump=Math.max(maxJump,Math.abs(x-previous));
      previous=x;
    }
  }
  assert.equal(gaps,0);
  assert(maxJump<.055, "unexpected sample jump on continuous signal: "+maxJump);
  console.log(rate+" Hz, 60 s with jitter, silent blocks:",gaps,"largest step:",maxJump.toFixed(4));

  // Worst-case cuts: a constant full-level input, then silence or a
  // channel change to its opposite polarity.
  const switched=makePlayer(rate);
  let last=0, peakStep=0, high=0, low=0;
  for(let i=0;i<rate*2;i+=128) {
    while(switched.write-switched.read<3500) {
      const ms=i*1000/rate;
      if(ms>650 && !switched.changed) {
        switched.port.onmessage({data:"flush"});
        switched.changed=true;
      }
      const data=ms>1100 && ms<1350 ? null : new Int16Array(800).fill(ms<=650 ? 30000 : -30000);
      switched.port.onmessage({data});
    }
    output.fill(0);
    switched.process([],[[output]]);
    for(const x of output) {
      peakStep=Math.max(peakStep,Math.abs(x-last));
      high=Math.max(x,high);
      low=Math.min(x,low);
      last=x;
    }
  }
  assert(high>.9 && low<-.9);
  assert(peakStep<.02,"abrupt squelch or channel change: "+peakStep);
  console.log(rate+" Hz, switches and squelch, largest step:",peakStep.toFixed(4));
}

// A non-secure LAN origin cannot rely on AudioWorklet. Exercise the same
// player through the fallback callback and its message-compatible port.
{
  const scope={};
  vm.runInNewContext(fs.readFileSync(__dirname+"/player.js","utf8"),scope);
  const node={connect:()=>{}};
  const p=scope.createLocalRadioPlayer({sampleRate:48000,createScriptProcessor:()=>node});
  const data=new Float32Array(1024);
  const render=()=>node.onaudioprocess({outputBuffer:{getChannelData:()=>data}});
  for(let i=0;i<5;i++) p.port.postMessage(new Int16Array(800).fill(12000));
  render();
  assert(data.some(x=>x>0.25));
  p.port.postMessage("flush");
  render();
  assert.equal(data.at(-1),0);
  render();
  assert(!data.some(Boolean));
  console.log("Local HTTP audio and flush passed");
}
