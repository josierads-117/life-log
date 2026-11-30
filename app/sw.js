// Offline support: the app shell is cached so Shelf opens with no connection.
// Pages and feed data are network-first (so updates arrive), covers are cache-first.
const SHELL = 'shelf-shell-v2';
const IMG = 'shelf-img-v1';
const FONT = 'shelf-font-v1';
const FILES = ['./', './index.html', './manifest.webmanifest', './icon.svg', './icon-180.png', './icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  const keep = [SHELL, IMG, FONT];
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => !keep.includes(k)).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), ms)); }

async function networkFirst(req, key) {
  const cache = await caches.open(SHELL);
  try {
    const res = await Promise.race([fetch(req), timeout(4000)]);
    if (res.ok) cache.put(key || req, res.clone());
    return res;
  } catch (err) {
    const hit = await cache.match(key || req, { ignoreSearch: true });
    if (hit) return hit;
    if (req.mode === 'navigate') return (await cache.match('./index.html')) || Response.error();
    return Response.error();
  }
}

async function cacheFirst(req, name) {
  const cache = await caches.open(name);
  const hit = await cache.match(req);
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res.ok || res.type === 'opaque') cache.put(req, res.clone());
    return res;
  } catch (err) {
    return Response.error();
  }
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const same = url.origin === self.location.origin;

  // data files are fetched with a ?t= cache-buster: keep one cached copy of each, not one per request
  const m = same && url.pathname.match(/\/data\/([\w-]+\.json)$/);
  if (m) {
    e.respondWith(networkFirst(req, new Request(new URL('data/' + m[1], self.registration.scope))));
    return;
  }
  // the app page is fetched with ?build= when checking for updates: cache it as the page itself
  if (same && url.searchParams.has('build')) {
    e.respondWith(networkFirst(req, new Request(new URL('./', self.registration.scope))));
    return;
  }
  if (same) { e.respondWith(networkFirst(req)); return; }
  if (url.host === 'fonts.googleapis.com' || url.host === 'fonts.gstatic.com') { e.respondWith(cacheFirst(req, FONT)); return; }
  if (req.destination === 'image') { e.respondWith(cacheFirst(req, IMG)); return; }
  // Everything else (GitHub sync, TVmaze, Open Library, Wikipedia, TMDB) goes straight to the network.
});
