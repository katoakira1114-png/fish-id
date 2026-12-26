const APP_CACHE = "fish-id-shell-v20";
const PHOTO_CACHE = "fish-id-photos-v1";
// 写真判定のモデルと計算ライブラリ（約40MB）。更新のたびに取り直さないよう別に持つ。モデルを替えたら番号を上げる
const MODEL_CACHE = "fish-id-model-v1";

const CORE_ASSETS = [
  "./",
  "./index.html",
  "./style.css",
  "./app.js",
  "./photo-id.js",
  "./photo-id.css",
  "./photo-id-worker.js",
  "./model/labels.json",
  "./manifest.json",
  "./data/families.json",
  "./data/search_index.json",
  "./data/pomacentridae.json",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(APP_CACHE).then((cache) => cache.addAll(CORE_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== APP_CACHE && k !== PHOTO_CACHE && k !== MODEL_CACHE)
          .map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "PRECACHE_DATA" && Array.isArray(data.urls)) {
    event.waitUntil(precacheData(data.urls, event.source));
  }
  if (data.type === "PRECACHE_PHOTOS" && Array.isArray(data.urls)) {
    event.waitUntil(precachePhotos(data.urls));
  }
});

// 釣りでよく出る科のデータを順に保存する（未保存の分だけ取得）
async function precacheData(urls, client) {
  const cache = await caches.open(APP_CACHE);
  let cached = 0;
  for (const u of urls) {
    const url = new URL(u, self.location.href).href;
    try {
      if (!(await cache.match(url))) {
        const res = await fetch(url);
        if (res && res.ok) await cache.put(url, res);
        else continue;
      }
      cached += 1;
    } catch (_) {
      // 圏外などで取れなかった分は次回起動時にやり直す
    }
  }
  if (client) client.postMessage({ type: "DATA_DONE", cached, total: urls.length });
}

async function precachePhotos(urls) {
  const cache = await caches.open(PHOTO_CACHE);
  const uniqueUrls = Array.from(new Set(urls.filter(Boolean)));
  let done = 0;

  // Limit concurrency to keep network smooth while populating offline cache
  const queue = [...uniqueUrls];
  async function worker() {
    while (queue.length > 0) {
      const url = queue.shift();
      try {
        const existing = await cache.match(url);
        if (!existing) {
          const req = new Request(url, { mode: "no-cors" });
          const res = await fetch(req);
          if (res && (res.ok || res.type === "opaque")) {
            await cache.put(url, res);
          }
        }
      } catch (_) {
        // Ignore transient offline/image fetch errors for individual photos
      }
      done += 1;
    }
  }

  const workers = Array.from({ length: 4 }, () => worker());
  await Promise.all(workers);

  const clients = await self.clients.matchAll();
  for (const client of clients) {
    client.postMessage({
      type: "PRECACHE_DONE",
      cached: done,
      total: uniqueUrls.length,
    });
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  const isSameOrigin = url.origin === self.location.origin;

  if (isSameOrigin && /\/(vendor\/ort\/|model\/.*\.onnx$)/.test(url.pathname)) {
    event.respondWith(
      caches.open(MODEL_CACHE).then(async (cache) => {
        const cached = await cache.match(request.url);
        if (cached) return cached;
        const res = await fetch(request);
        if (res.ok) event.waitUntil(cache.put(request.url, res.clone()));
        return res;
      })
    );
    return;
  }

  if (isSameOrigin) {
    // Stale-while-revalidate for local app shell & data
    event.respondWith(
      caches.open(APP_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        const fetchPromise = fetch(request)
          .then((res) => {
            if (res && res.ok) {
              cache.put(request, res.clone());
            }
            return res;
          })
          .catch(() => cached);
        return cached || fetchPromise;
      })
    );
    return;
  }

  // Cache-first for external representative photos
  if (request.destination === "image" || /\.(jpe?g|png|webp)(\?|$)/i.test(url.pathname)) {
    event.respondWith(
      caches.open(PHOTO_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        if (cached) return cached;
        try {
          const res = await fetch(request);
          if (res && (res.ok || res.type === "opaque")) {
            cache.put(request, res.clone());
          }
          return res;
        } catch (_) {
          return new Response("", { status: 504, statusText: "Offline image unavailable" });
        }
      })
    );
  }
});
