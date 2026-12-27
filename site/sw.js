/* Service worker: opens the app instantly, keeps an offline copy, receives Web Push.
   App files: the saved copy first, then a check for a newer one in the background.
   Data files: network first (they must be fresh), the saved copy only when offline. */
const CACHE = "app-v1"; // keep the name: the page reads its saved copy from this cache
const SHELL = ["./", "manifest.json", "icons/icon-180.png", "icons/icon-192.png", "icons/icon-512.png", "icons/icon.svg"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL.map(u => new Request(u, { cache: "reload" })))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== "nav").map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (req.mode === "navigate") return e.respondWith(page(e));
  url.search = "";                                // data files are fetched with ?t=..., cache them under one key
  e.respondWith(url.pathname.endsWith(".enc.json") || url.pathname.endsWith("status.json") ? fresh(req, url.href) : saved(e, req, url.href));
});

const keep = (key, res) => { const copy = res.clone(); return caches.open(CACHE).then(c => c.put(key, copy)); };
async function fresh(req, key) {
  try { const res = await fetch(req); if (res.ok) await keep(key, res); return res; }
  catch { return (await caches.match(key)) || Response.error(); }
}
async function saved(e, req, key) {
  const hit = await caches.match(key), net = fetch(req).then(async res => { if (res.ok) await keep(key, res); return res; });
  if (!hit) return net;
  e.waitUntil(net.catch(() => {})); return hit;
}
/* The page itself: show the saved one now. If the server has a newer one, save it and tell the open app. */
async function page(e) {
  const key = new URL("./", self.registration.scope).href, hit = await caches.match(key);
  const old = hit ? hit.clone().text() : null;    // read it now: once handed to the page it cannot be read again
  const net = fetch(key, { cache: "no-cache" }).then(async res => {
    if (!res.ok) return res;
    const text = await res.clone().text(), before = await old;
    await keep(key, res);
    if (hit && text !== before) (await self.clients.matchAll({ type: "window" })).forEach(c => c.postMessage("new-version"));
    return res;
  });
  if (!hit) return net;
  e.waitUntil(net.catch(() => {})); return hit;
}

self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || "אימונים", {
    body: d.body || "",
    icon: "icons/icon-192.png",
    badge: "icons/icon-192.png",
    tag: d.tag,
    data: { url: d.url || "./" },
    lang: "he",
    dir: "rtl",
  }));
});

// On iPhone a tap on a notification may not navigate the open app, so the target is also
// left in Cache Storage; the page picks it up when it comes back to the foreground.
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "./", self.registration.scope).href;
  e.waitUntil((async () => {
    const c = await caches.open("nav");
    await c.put("pending-url", new Response(url));
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (wins.length) {
      await wins[0].focus();
      if ("navigate" in wins[0]) { try { await wins[0].navigate(url); } catch {} }
    } else {
      await self.clients.openWindow(url);
    }
  })());
});
