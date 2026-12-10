// Offline support: cache-first for the app shell and hashed static assets,
// runtime cache for the heavy Pyodide CDN (large, rarely changes), and
// network-only for API calls (notes/data must never be served stale).
const SHELL = 'rama-shell-v3'
const HEAVY = 'rama-heavy-v1'
const PRECACHE = ['/', '/manifest.webmanifest', '/icon.png', '/icon-dark.png']
// Cross-origin hosts allowed into the runtime cache — pinned heavy deps only.
const HEAVY_HOSTS = ['cdn.jsdelivr.net']
const HEAVY_PATH = '/pyodide/'

self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting()))
})
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys =>
    Promise.all(keys.filter(k => k !== SHELL && k !== HEAVY).map(k => caches.delete(k))))
    .then(() => self.clients.claim()))
})

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url)
  if (e.request.method !== 'GET') return
  // API/auth stays network-only — never cache user data.
  if (url.pathname.startsWith('/api') || url.pathname.startsWith('/v1')) return

  // Heavy CDN assets (Pyodide runtime + wheels): cache-first, fall back to
  // network. Opaque responses are fine — we only ever GET them.
  if (HEAVY_HOSTS.includes(url.hostname) && url.pathname.includes(HEAVY_PATH)) {
    e.respondWith(
      caches.open(HEAVY).then(cache =>
        cache.match(e.request).then(hit => hit || fetch(e.request).then(res => {
          if (res.ok || res.type === 'opaque') cache.put(e.request, res.clone())
          return res
        }))
      )
    )
    return
  }

  if (url.origin !== location.origin) return
  e.respondWith(
    caches.match(e.request, { cacheName: SHELL }).then(hit => hit || fetch(e.request).then(res => {
      if (res.ok && (url.pathname.startsWith('/assets/') || PRECACHE.includes(url.pathname))) {
        const copy = res.clone()
        caches.open(SHELL).then(c => c.put(e.request, copy))
      }
      return res
    }).catch(() => caches.match('/', { cacheName: SHELL })))
  )
})
