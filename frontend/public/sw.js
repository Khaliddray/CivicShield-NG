/* CivicShield NG offline shell service worker.
 *
 * INVARIANT: this worker caches ONLY static application-shell assets.
 * It never intercepts, caches or replays /api/ responses, authentication
 * tokens, citizen reports, tracking results, registry documents or alerts.
 * Offline users see the shell plus an explicit disclaimer, never stale
 * "official" information presented as current.
 */
'use strict';

const CACHE_VERSION = 'civicshield-shell-v1';
const SHELL_ASSETS = ['/', '/index.html'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

function isApiOrSensitive(url) {
  const path = url.pathname.toLowerCase();
  return (
    path.startsWith('/api/') ||
    path.startsWith('/auth') ||
    path.startsWith('/docs') ||
    path.startsWith('/openapi') ||
    path.includes('/verify-ledger') ||
    url.searchParams.has('token') ||
    url.searchParams.has('code') ||
    url.searchParams.has('reference')
  );
}

function isStaticAsset(url, request) {
  if (url.origin !== self.location.origin) return false;
  return (
    request.mode === 'navigate' ||
    /\.(js|css|svg|png|jpg|jpeg|webp|ico|woff2?|ttf|map)$/i.test(url.pathname)
  );
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (isApiOrSensitive(url) || !isStaticAsset(url, request)) return;

  if (request.mode === 'navigate') {
    // Network first: an online user always gets the current shell.
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put('/index.html', copy));
          }
          return response;
        })
        .catch(() => caches.match('/index.html').then((cached) => cached || Response.error())),
    );
    return;
  }

  // Static hashed assets are immutable: cache first, then network fill.
  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy));
        }
        return response;
      });
    }),
  );
});
