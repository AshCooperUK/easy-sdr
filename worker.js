"use strict";
// Never cache personal data, radio controls, recordings, credentials or streams.
self.addEventListener("install",event=>event.waitUntil(self.skipWaiting()));
self.addEventListener("activate",event=>event.waitUntil(self.clients.claim()));
self.addEventListener("fetch",event=>{
  if(event.request.mode!=="navigate" || new URL(event.request.url).pathname!=="/")return;
  event.respondWith(fetch(event.request).catch(()=>new Response(
    '<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Easy SDR</title><body style="background:#10272f;color:white;font:18px system-ui;padding:10vw"><h1>Easy SDR</h1><p>Reconnect to your receiver to listen.</p><a style="color:#8ce5be" href="/">Try again</a></body></html>',
    {headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store"}})));
});
