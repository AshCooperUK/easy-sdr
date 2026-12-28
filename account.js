"use strict";
(()=>{
  const get=id=>document.getElementById(id);
  async function send(action,secret) {
    const response=await fetch("/account/"+action,{
      method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({secret})
    });
    const data=await response.json();
    if(!response.ok) throw new Error(data.message || "Please sign in again.");
    return data.message;
  }
  if(get("signIn")) {
    get("signIn").onsubmit=async event=>{
      event.preventDefault();
      const button=event.target.querySelector("button");
      button.disabled=true;
      get("error").textContent="";
      try {
        await send("login",get("secret").value);
        location.replace("/");
      } catch(error) {
        get("error").textContent=error.message;
        get("secret").select();
        button.disabled=false;
      }
    };
    return;
  }
  const section=get("webPassword"),form=get("passwordForm"),status=get("passwordStatus");
  section.hidden=false;
  get("signOut").hidden=false;
  get("signOut").onclick=async()=>{
    try {await send("logout");location.replace("/")}
    catch {section.open=true;status.textContent="Could not sign out. Please try again."}
  };
  get("advanced").addEventListener("close",()=>{
    form.reset();
    status.textContent="";
    section.open=false;
  });
  form.onsubmit=async event=>{
    event.preventDefault();
    if(get("newPassword").value!==get("repeatPassword").value) {
      status.textContent="The passwords do not match.";
      return;
    }
    const button=form.querySelector("button");
    button.disabled=true;
    try {
      status.textContent=await send("password",get("newPassword").value);
      form.reset();
    } catch(error) {
      status.textContent=error.message;
    } finally {button.disabled=false}
  };
  // A revoked or expired session should return to sign-in, not retry forever.
  async function check() {
    if(document.hidden) return;
    try {
      const r=await fetch("/check.js",{cache:"no-store"});
      if(r.status===401) location.replace("/");
    } catch {}
  }
  document.addEventListener("visibilitychange",check);
  setInterval(check,30000);
})();
