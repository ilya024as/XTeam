// XGPT offline shell.
//
// History: the first version answered navigations from a cached copy of the
// document, so after a rebuild the owner kept seeing a dashboard that no
// longer existed on disk (proven with a screenshot where every tab label and
// bundle hash was stale). The rules now:
//   * a navigation document is always fetched with `cache: 'no-store'`,
//   * only content-addressed build assets, icons and the manifest are cached,
//   * the cache generation is the asset-manifest hash (injected by the Vite
//     plugin below), so a new build activates a new cache and purges the old.
// The two marker lines are rewritten by `xgpt-shell-precache` in vite.config.ts.
const CACHE_VERSION = 'xgpt-shell-v1';
const BUILD_ASSETS = [];
const SHELL_URLS = [
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/maskable-512.png',
  '/icons/xgpt-mark.svg',
];

const OFFLINE_MESSAGE = 'آفلاین هستید؛ داده‌های خصوصی ذخیره نشده‌اند.';

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => cache.addAll([...SHELL_URLS, ...BUILD_ASSETS]))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith('xgpt-shell-') && key !== CACHE_VERSION).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) {
    return;
  }

  const isNavigation = request.mode === 'navigate' ||
    url.pathname === '/' || url.pathname === '/index.html';
  const isHashedAsset = url.pathname.startsWith('/assets/') ||
    url.pathname.startsWith('/icons/') ||
    url.pathname === '/manifest.webmanifest';
  if (!isNavigation && !isHashedAsset) return;

  event.respondWith((async () => {
    try {
      // Never let a cached document decide which build the owner sees.
      const response = await fetch(request, isNavigation ? { cache: 'no-store' } : undefined);
      const cacheControl = response.headers.get('cache-control') ?? '';
      if (isHashedAsset && response.ok && !/private|no-store/i.test(cacheControl) && !response.headers.has('set-cookie')) {
        const cache = await caches.open(CACHE_VERSION);
        await cache.put(request, response.clone());
      }
      return response;
    } catch {
      const cache = await caches.open(CACHE_VERSION);
      const cached = await cache.match(request);
      if (cached) return cached;
      return new Response(OFFLINE_MESSAGE, {
        status: 503,
        headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' },
      });
    }
  })());
});
