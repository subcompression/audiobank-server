// audiobank service worker.
// - App shell (index.html + hashed assets): network first, cache fallback -> opens offline.
// - Covers (/api/lms/artwork, /api/lms/image): cache first, bounded.
// - Everything else under /api (status, SSE, editorial): never cached.

const SHELL = "audiobank-shell-v2";
const IMAGES = "audiobank-images-v2";
const MAX_IMAGES = 600;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((c) => c.addAll(["/", "/manifest.webmanifest", "/icon.svg", "/icon-192.png"])));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => ![SHELL, IMAGES].includes(k)).map((k) => caches.delete(k))),
    ),
  );
  self.clients.claim();
});

async function trim(cacheName, max) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  for (let i = 0; i < keys.length - max; i++) await cache.delete(keys[i]);
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/api/lms/artwork/") || url.pathname === "/api/lms/image") {
    event.respondWith(
      caches.open(IMAGES).then(async (cache) => {
        const hit = await cache.match(req);
        if (hit) return hit;
        const res = await fetch(req);
        // PNG is what Lyrion sends when it has no picture: never keep that, a cover may follow later
        if (res.ok && !(res.headers.get("content-type") ?? "").includes("png")) {
          cache.put(req, res.clone());
          trim(IMAGES, MAX_IMAGES);
        }
        return res;
      }),
    );
    return;
  }

  if (url.pathname.startsWith("/api/") || url.pathname === "/docs" || url.pathname === "/openapi.json") return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok && (req.mode === "navigate" || url.pathname.startsWith("/assets/"))) {
          const copy = res.clone();
          caches.open(SHELL).then((c) => c.put(req.mode === "navigate" ? "/" : req, copy));
        }
        return res;
      })
      .catch(async () => (await caches.match(req.mode === "navigate" ? "/" : req)) ?? Response.error()),
  );
});
