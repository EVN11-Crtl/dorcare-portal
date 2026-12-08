// Makes the portal installable and shows a plain message when there is no connection.
// Pages and records are NEVER stored on the device: only the offline notice and its look.
const CACHE = "dorsu-offline-40";
const KEEP = ["/static/offline.html", "/static/style.css", "/static/logo.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(c => c.addAll(KEEP)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(caches.keys()
    .then(names => Promise.all(names.filter(n => n !== CACHE).map(n => caches.delete(n))))
    // let the browser start fetching a page while this script is still waking up
    .then(() => self.registration.navigationPreload && self.registration.navigationPreload.enable())
    .then(() => self.clients.claim()));
});

// A new update. The push itself is empty, so the words are fixed here and carry no details.
self.addEventListener("push", event => {
  event.waitUntil(self.registration.showNotification("DOrCare", {
    body: "You have a new update. Open the portal to see it.",
    icon: "/static/icon-192.png", tag: "dorsu-update", renotify: true,
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  // a new window, so that a half-filled form in an open one is not thrown away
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
