// ResearchShelf service worker: keeps the app shell available offline,
// serves papers saved for offline reading when the network is gone, and
// shows push notifications.
const SHELL = 'rs-shell-v1'
const OFFLINE = 'rs-offline'
// Small, per-user responses the app needs to start; refreshed whenever online.
const BOOT = ['/api/me', '/api/auth/status', '/api/me/prefs']

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.add('/')).catch(() => {}))
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith('rs-shell-') && name !== SHELL) await caches.delete(name)
    }
    await self.clients.claim()
  })())
})

async function networkFirst(request, cacheName, cacheKey) {
  try {
    const response = await fetch(request)
    if (response.ok && cacheName) {
      const cache = await caches.open(cacheName)
      await cache.put(cacheKey || request, response.clone())
    }
    return response
  } catch (error) {
    const cached = await caches.match(cacheKey || request, { ignoreVary: true })
    if (cached) return cached
    throw error
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request)
  if (cached) return cached
  const response = await fetch(request)
  if (response.ok) (await caches.open(SHELL)).put(request, response.clone())
  return response
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  // Narration streams in byte ranges; the browser handles those itself.
  if (url.pathname.endsWith('/audio/file')) return
  if (request.mode === 'navigate') {
    // Every page is the SPA; offline, the cached shell renders it.
    event.respondWith(networkFirst(request, SHELL, '/'))
  } else if (url.pathname.startsWith('/assets/')) {
    // Hashed file names: a cached copy is always the right one.
    event.respondWith(cacheFirst(request))
  } else if (BOOT.includes(url.pathname)) {
    event.respondWith(networkFirst(request, OFFLINE, url.pathname))
  } else if (url.pathname.startsWith('/api/')) {
    // Saved papers answer from the offline cache only when the network fails.
    event.respondWith(fetch(request).catch(async (error) => {
      const cached = await caches.match(url.pathname + url.search, { cacheName: OFFLINE, ignoreVary: true })
      if (cached) return cached
      throw error
    }))
  }
})

self.addEventListener('push', (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = { title: 'ResearchShelf', body: event.data ? event.data.text() : '' }
  }
  event.waitUntil(self.registration.showNotification(data.title || 'ResearchShelf', {
    body: data.body || '',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    tag: data.url || 'researchshelf',
    data: { url: data.url || '/' },
  }))
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = new URL(event.notification.data?.url || '/', self.location.origin).href
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const client of windows) {
      if (new URL(client.url).origin === self.location.origin && 'focus' in client) {
        await client.focus()
        if ('navigate' in client) await client.navigate(target)
        return
      }
    }
    await self.clients.openWindow(target)
  })())
})
