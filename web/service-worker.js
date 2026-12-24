const CACHE="swing-score-mobile-v67.2-render-options-2";
const SHELL=["/","/assets/app.css","/assets/perp-volume.js","/assets/perp-volume.css","/assets/app.js","/assets/watch-opens.js","/assets/charts.js","/assets/opening.js","/assets/opening.css","/assets/desk.css","/assets/desk.js","/assets/preview.json","/manifest.webmanifest","/assets/icon-192.png","/assets/icon-512.png"];
self.addEventListener("install",event=>event.waitUntil((async()=>{
  const cache=await caches.open(CACHE);
  await cache.addAll(SHELL.map(path=>new Request(path,{cache:"reload"})));
  await self.skipWaiting();
})()));
self.addEventListener("activate",event=>event.waitUntil((async()=>{
  const keys=await caches.keys();
  await Promise.all(keys.filter(k=>k.startsWith("swing-score-mobile-")&&k!==CACHE).map(k=>caches.delete(k)));
  await self.clients.claim();
})()));
self.addEventListener("fetch",event=>{
  const req=event.request,u=new URL(req.url);
  if(req.method!=="GET"||u.origin!==self.location.origin||u.pathname.startsWith("/api/"))return;
  const path=req.mode==="navigate"?"/":u.pathname;
  if(!SHELL.includes(path))return;
  event.respondWith((async()=>{
    const cache=await caches.open(CACHE);
    return (await cache.match(path))||fetch(req);
  })());
});
