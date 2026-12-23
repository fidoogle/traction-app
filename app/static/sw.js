// Makes the app installable ("Add to Home Screen"). It deliberately caches nothing and
// answers no request itself: every page and every recording goes to the server, so church
// data is never held in a service-worker cache.
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) { event.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function () { /* the browser handles it as usual */ });
