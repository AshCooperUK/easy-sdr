// The USB clock and the speaker clock are independent. Keep one continuous
// stream, including the fractional source position across packet boundaries.
const RATE = 25000, BLOCK = 800, FADE = 125, SIZE = 16384, MASK = SIZE-1;
const TARGET = 3.5*BLOCK;

// Plain HTTP on a home network may lack AudioWorklet. Both paths use
// the same PCM queue, resampler and channel-change fades.
const worklet = typeof AudioWorkletProcessor!=="undefined";
const BaseProcessor = worklet ? AudioWorkletProcessor : class {
  constructor() { this.port={postMessage:data=>this.port.onmessage({data})}; }
};
class RadioPlayer extends BaseProcessor {
  constructor(rate) {
    super();
    this.rate=worklet ? sampleRate : rate;
    this.ring = new Float32Array(SIZE);
    this.read = this.write = 0;
    this.running = this.open = false;
    this.releaseEnd = Infinity;
    this.speed = 1;
    this.fade = new Float32Array(FADE);
    for(let i=0;i<FADE;i++) this.fade[i]=.5-.5*Math.cos(Math.PI*i/FADE);
    this.port.onmessage = ({data}) => {
      if(data==="flush") this.flush();
      else this.push(data);
    };
  }

  // Preserve just enough of the old channel for a smooth 5 ms release.
  flush() {
    if(this.running) {
      this.write = Math.min(this.write, this.releaseEnd, Math.ceil(this.read)+FADE);
      this.fadeTail();
      this.releaseEnd = this.write;
    } else {
      this.write = this.read;
    }
    this.open = false;
  }

  fadeTail() {
    const n = Math.min(FADE,this.write-Math.ceil(this.read));
    for(let i=0;i<n;i++) {
      this.ring[(this.write-1-i)&MASK] *= this.fade[Math.floor(i*FADE/n)];
    }
  }

  push(pcm) {
    if(this.write-this.read>10*BLOCK) this.flush();
    if(!pcm && this.open) this.fadeTail();
    for(let i=0;i<BLOCK;i++) {
      let value=pcm ? pcm[i]/32768 : 0;
      if(!this.open && i<FADE) value*=this.fade[i];
      this.ring[(this.write+i)&MASK]=value;
    }
    this.write+=BLOCK;
    this.open=!!pcm;
  }

  process(inputs,outputs) {
    const out=outputs[0][0], ring=this.ring;
    const queued=this.write-this.read;
    if(!this.running) {
      if(queued<4*BLOCK) return true;
      this.running=true;
      this.speed=1;
    }
    // Correct slow clock drift without dropping entire chunks. Ignore most
    // of the packet-to-packet timing jitter by smoothing the correction.
    const correction=Math.max(-.003,Math.min(.003,(queued-TARGET)*.000002));
    this.speed+=(1+correction-this.speed)*.004;
    const step=RATE/this.rate*this.speed;
    for(let i=0;i<out.length;i++) {
      const end=Math.min(this.releaseEnd,this.write);
      const left=end-this.read;
      if(left<3) {
        this.read=end;
        this.running=false;
        if(this.write===end) this.open=false;
        this.releaseEnd=Infinity;
        break;
      }
      const j=Math.floor(this.read), t=this.read-j;
      const a=ring[(j-1)&MASK], b=ring[j&MASK], c=ring[(j+1)&MASK], d=ring[(j+2)&MASK];
      const value=b+.5*t*(c-a+t*(2*a-5*b+4*c-d+t*(3*(b-c)+d-a)));
      out[i]=left<FADE ? value*this.fade[Math.floor(left)] : value;
      this.read+=step;
    }
    return true;
  }
}
if(worklet) registerProcessor("radio-player",RadioPlayer);
else globalThis.createLocalRadioPlayer=context=>{
  const processor=new RadioPlayer(context.sampleRate);
  const node=context.createScriptProcessor(1024,0,1);
  node.onaudioprocess=event=>{
    const out=event.outputBuffer.getChannelData(0);
    out.fill(0);
    processor.process([],[[out]]);
  };
  return {port:processor.port,connect:output=>node.connect(output)};
};
