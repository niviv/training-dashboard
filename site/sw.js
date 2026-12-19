/* Service worker: offline copy of the app + Web Push.
   Network first for everything (data must be fresh), cache as the offline fallback. */
const CACHE = "app-v1"; // keep the name: the page reads its saved copy from this cache
const SHELL = ["./", "index.html", "manifest.json", "icons/icon-180.png", "icons/icon-192.png", "icons/icon-512.png", "icons/icon.svg"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== "nav").map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== location.origin) return;
  const key = new URL(req.url); key.search = "";  // data files are fetched with ?t=..., cache them under one key
  e.respondWith(
    fetch(req).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(key.href, copy)); }
      return res;
    }).catch(() => caches.match(key.href).then(r => r || caches.match("index.html")))
  );
});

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
