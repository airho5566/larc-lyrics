const CACHE_NAME = 'larc-lyrics-v4';

const PRECACHE_ASSETS = [
  './',
  './index.html',
  './style.css',
  './app.js',
  './manifest.json',
  './icons/icon.svg',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './assets/covers/dune.webp',
  './assets/covers/tierra.webp',
  './assets/covers/heavenly.webp',
  './assets/covers/true.webp',
  './assets/covers/heart.webp',
  './assets/covers/ark.webp',
  './assets/covers/ray.webp',
  './assets/covers/real.webp',
  './assets/covers/smile.webp',
  './assets/covers/awake.webp',
  './assets/covers/kiss.webp',
  './assets/covers/butterfly.webp',
  './assets/covers/singles.webp',
  './assets/covers/cw.webp',
  './assets/covers/rarities.webp',
  './data/albums.json',
  './data/dune.json',
  './data/tierra.json',
  './data/heavenly.json',
  './data/true.json',
  './data/heart.json',
  './data/ark.json',
  './data/ray.json',
  './data/real.json',
  './data/smile.json',
  './data/awake.json',
  './data/kiss.json',
  './data/butterfly.json',
  './data/singles.json',
  './data/cw.json',
  './data/rarities.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  event.respondWith(
    caches.match(request).then((cachedResponse) => {
      if (cachedResponse) {
        return cachedResponse;
      }

      return fetch(request)
        .then((networkResponse) => {
          if (
            networkResponse &&
            networkResponse.status === 200 &&
            networkResponse.type === 'basic'
          ) {
            const responseClone = networkResponse.clone();
            caches.open(CACHE_NAME).then((cache) => {
              cache.put(request, responseClone);
            });
          }
          return networkResponse;
        })
        .catch(() => {
          if (request.mode === 'navigate') {
            return caches.match('./index.html');
          }
          return new Response('', { status: 503, statusText: 'Offline' });
        });
    })
  );
});
