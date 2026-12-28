"use strict";
const host=document.currentScript.dataset.stream;
const retry=document.getElementById("retry");
function probe(id,url,request,expected,success,failure) {
  const text=document.getElementById(id);
  text.textContent="Checking…";
  text.className="";
  return new Promise(resolve=>{
    const ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+url);
    const timer=setTimeout(()=>finish(false,failure),9500);
    function finish(ok,message) {
      clearTimeout(timer);
      ws.onclose=ws.onmessage=null;
      ws.close();
      text.className=ok?"ok":"bad";
      text.textContent=message;
      resolve();
    }
    if(request) ws.onopen=()=>ws.send(request);
    ws.onmessage=({data})=>data===expected ? finish(true,success) :
      finish(false,id==="radio"?data:failure);
    ws.onclose=()=>finish(false,failure);
  });
}
async function test() {
  retry.disabled=true;
  await Promise.all([
    probe("store",location.host+"/library",'{"action":"check"}',"ok","Ready to save your channels.",
      "Cannot read or write presets. Check the .scanner-data folder and restart the scanner."),
    probe("radio",host+"/probe",null,"live","Live samples received. Press a channel or Scan all to hear audio.",
      host===location.host?"Reconnect the USB receiver and run the Linux launcher again.":
      "Start the receiver helper on this computer, then test again.")
  ]);
  retry.disabled=false;
}
retry.onclick=test;
test();
