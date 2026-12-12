

const CACHE = "kalinga-offline-59";
const KEEP = ["/static/offline.html", "/static/style.css", "/static/logo-sm.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(c => c.addAll(KEEP)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(caches.keys()
    .then(names => Promise.all(names.filter(n => n !== CACHE).map(n => caches.delete(n))))

    .then(() => self.registration.navigationPreload && self.registration.navigationPreload.enable())
    .then(() => self.clients.claim()));
});

self.addEventListener("push", event => {
  event.waitUntil(self.registration.showNotification("Kalinga", {
    body: "You have a new update. Open the portal to see it.",
    icon: "/static/icon-192.png", tag: "kalinga-update", renotify: true,
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();

  event.waitUntil(self.clients.openWindow("/notifications"));
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin) return;
  if (request.mode === "navigate") {
    event.respondWith(Promise.resolve(event.preloadResponse)
      .then(early => early || fetch(request))
      .catch(() => caches.match("/static/offline.html")));
  } else if (KEEP.includes(url.pathname)) {
    event.respondWith(fetch(request).catch(() => caches.match(url.pathname)));
  }
});
