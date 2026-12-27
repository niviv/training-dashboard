// Test for site/sw.js: opens from the saved copy, updates it in the background, data is always fresh first.
const fs = require("fs"), path = require("path"), assert = require("assert");
const src = fs.readFileSync(process.argv[2] || path.join(__dirname, "..", "site", "sw.js"), "utf8");
class Res {                                       // like the browser's Response: a body can be read once
  constructor(body, ok = true) { this.body = body; this.ok = ok; this.used = false; }
  clone() { if (this.used) throw new TypeError("body already used"); return new Res(this.body, this.ok); }
  async text() { if (this.used) throw new TypeError("body already used"); this.used = true; return this.body; }
  static error() { return new Res("", false); }
}
const ROOT = "https://x.io/app/", store = new Map(), messages = [], on = {};
let server = {}, online = true;
const urlOf = r => typeof r === "string" ? new URL(r, ROOT).href : r.url;
const cache = { put: async (k, r) => { store.set(urlOf(k), await r.text()); }, match: async k => store.has(urlOf(k)) ? new Res(store.get(urlOf(k))) : undefined,
  addAll: async l => { for (const x of l) store.set(urlOf(x), server[urlOf(x)] || ""); } };
const caches = { open: async () => cache, match: cache.match, keys: async () => ["app-v1"], delete: async () => {} };
const self = { addEventListener: (n, f) => { on[n] = f; }, registration: { scope: ROOT }, skipWaiting() {}, clients: { claim() {}, matchAll: async () => [{ postMessage: m => messages.push(m) }] } };
const fetch = async r => { await new Promise(s => setTimeout(s, 5)); if (!online) throw new TypeError("offline"); return new Res(server[urlOf(r).split("?")[0]] || ""); };
class Request { constructor(u, o) { this.url = new URL(u, ROOT).href; Object.assign(this, o); } }
new Function("self", "caches", "fetch", "location", "Response", "Request", src)(self, caches, fetch, { origin: "https://x.io" }, Res, Request);

async function get(url, mode = "cors") {
  const wait = []; let answer;
  on.fetch({ request: { url: new URL(url, ROOT).href, method: "GET", mode }, respondWith: p => { answer = p; }, waitUntil: p => wait.push(p) });
  const text = await (await answer).text();       // the page reads the answer at once, as a browser does
  await Promise.all(wait); return text;
}
(async () => {
  server = { [ROOT]: "v1", [ROOT + "data.enc.json"]: "d1", [ROOT + "icons/icon.svg"]: "i1" };
  const w = []; on.install({ waitUntil: p => w.push(p) }); await Promise.all(w);
  assert.strictEqual(await get("./", "navigate"), "v1"); assert.deepStrictEqual(messages, []);
  server[ROOT] = "v2";
  assert.strictEqual(await get("./", "navigate"), "v1", "opens from the saved copy");
  assert.deepStrictEqual(messages, ["new-version"], "tells the open app");
  assert.strictEqual(await get("./#/ready", "navigate"), "v2", "the next opening is the new version");
  assert.strictEqual(messages.length, 1);
  assert.strictEqual(await get("data.enc.json?t=1"), "d1"); server[ROOT + "data.enc.json"] = "d2";
  assert.strictEqual(await get("data.enc.json?t=2"), "d2", "data comes from the network");
  online = false;
  assert.strictEqual(await get("data.enc.json?t=3"), "d2", "offline: the saved data");
  assert.strictEqual(await get("./", "navigate"), "v2", "offline: the saved app");
  console.log("OK service worker");
})().catch(e => { console.log("FAILED", e.message); process.exit(1); });
