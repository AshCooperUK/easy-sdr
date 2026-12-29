// Run with node test_airband.js. No SDR, browser or speech model required.
"use strict";
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const plane=fs.readFileSync(__dirname+"/plane.js","utf8");
function section(a,b){
  const start=plane.indexOf(a),end=plane.indexOf(b,start);
  assert.ok(start>=0&&end>start);
  return plane.slice(start,end);
}
const matchCall=vm.runInNewContext(section(" const telephony="," function endVoice()")+"\nmatchCall");
const traffic=["BAW314","QTR8140","BAW3140","KLM923","GABCD","RYR700","EZY73L"].map(flight=>({flight,pos:[51,0]}));
const tests=[
 ["speedbird three one four","BAW314"],["speedbrid three one four","BAW314"],["speed byrd tree wun fower","BAW314"],["speed bird drei eins vier","BAW314"],["speedbird tres uno cuatro","BAW314"],["speedbird trois un quatre","BAW314"],["speedbird three one four zero","BAW3140"],["speedbird three one four seven",null],["qatari eight one four zero","QTR8140"],["k l m niner two three","KLM923"],["golf alpha bravo charlie delta","GABCD"],["ryanair seven double zero","RYR700"],["easy seven three lima","EZY73L"],["climb flight level three one four",null],["speedbird three one four and ryanair seven double zero",null]
];
for(const [phrase,want] of tests){const a=matchCall(phrase,traffic); if((a?.flight??null)!==want)throw Error(phrase)}
if(matchCall("speedbird three one four",[...traffic,traffic[0]]))throw Error("duplicate")
console.log(tests.length+1,"callsign checks passed");
const a={flight:"RYR2236",pos:[52,1],age:5},b={...a,flight:"BAW2236"};
const check=(phrase,rows=[a])=>matchCall(phrase,rows,()=>true);
for(const phrase of ["two two three six","2236","double two tree six","twenty two thirty six",
                    "2236 descend flight level eight zero","roger 2236","deux deux trois six","dos dos tres seis"]){
  assert.equal(check(phrase)?.numberOnly,true,phrase);
  assert.equal(check(phrase)?.flight,a.flight);
  assert.equal(check(phrase,[a,b]),null);
}
for(const phrase of ["squawk 2236","heading 2236","flight level 2236","contact 2236","QNH 2236",
                    "two two three six seven","2236 decimal five","2236 feet","2236 kilo","223","ryanair 2237",
                    "speedbird 2236","2236 and 2236","two to three six","2236 uncertain"]){
  assert.equal(check(phrase),null,phrase);
}
for(const phrase of ["ryan air two two three six","ryanair twenty two thirty six","RYR2236"]){
  assert.equal(check(phrase,[a,b]),a);
}
assert.equal(check("2236",[{...a,age:60}]),null);
assert.equal(check("2236",[a,{...b,flight:"BAW1",squawk:"2236"}]),null);
assert.equal(check("2236",[{...a,pos:null}]),null);
assert.equal(matchCall("2236",[a],()=>false),null);
const ctx={listening:true,airThreshold:3,airLast:0,airPeak:0,airUntil:0,lastAir:"125275000",performance:{now:()=>ms}};
let ms=100;
const pass=vm.runInNewContext(section(" function passAirband("," function airLabel(")+"\npassAirband",ctx);
const hz=125275000;
assert.ok(!pass(hz,1));
assert.ok(pass(hz,6));
ms+=180;
assert.ok(pass(hz,0));
ms+=80;
assert.ok(!pass(hz,0));
ctx.airThreshold=0;
assert.ok(pass(hz,0));
assert.ok(!pass(hz+25000,60));
ctx.listening=false;
assert.ok(!pass(hz,60));
console.log("Airband weak audio, fade, open squelch, shorthand, ambiguity and stale report checks passed");

ctx.listening=true;ctx.airThreshold=3;ctx.airUntil=0;
const quiet=new Uint8Array(40).fill(32);
assert.equal(pass(hz,2,quiet),false);
assert.equal(pass(hz,2,new Uint8Array(40).fill(98)),false);
const neighbour=quiet.slice();neighbour[3]=220;
assert.equal(pass(hz,2,neighbour),false);
const weak=quiet.slice();weak[19]=108;weak[20]=95;
assert.equal(pass(hz,3,weak),true);
ms+=300;ctx.airThreshold=8;
assert.equal(pass(hz,3,weak),false);
console.log("Weak AM carrier, raised noise, adjacent peak and manual threshold checks passed");
