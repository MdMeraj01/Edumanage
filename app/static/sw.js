/* Service worker: installable app, offline page, fast static files, and push notifications with the app-icon badge. */
const VERSION = "v5";
const STATIC = "static-" + VERSION;
const OFFLINE_URL = "/offline";

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(STATIC)
      .then((cache) => cache.addAll([OFFLINE_URL, "/pwa/icon/192.png"]))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("static-") && k !== STATIC).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Dynamic documents, PDFs and private photos must always come fresh from the server.
  if (url.pathname.endsWith(".pdf") || url.pathname.includes("/documents") || url.pathname.startsWith("/id-cards") || url.pathname.endsWith("/photo")) {
    return;
  }

  // Pages are never cached (they hold private data). Offline, show a friendly page instead of the browser error.
  if (req.mode === "navigate") {
    event.respondWith(fetch(req, { cache: "no-store" }).catch(() => caches.match(OFFLINE_URL)));
    return;
  }
  // Styles, scripts and icons: prefer fresh network copy so updates take effect immediately, fall back to cache offline.
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/pwa/icon/")) {
    event.respondWith(
      caches.open(STATIC).then(async (cache) => {
        try {
          const res = await fetch(req);
          if (res && res.ok) cache.put(req, res.clone());
          return res;
        } catch (e) {
          const hit = await cache.match(req);
          return hit || Response.error();
        }
      })
    );
  }
});

// A push arrived: always show it (phones require that), set the number on the app icon, and tell any open page.
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; }
  catch (e) { data = { title: "New notification", body: event.data ? event.data.text() : "" }; }
  const title = data.title || "New notification";
  const options = {
    body: data.body || "",
    icon: data.icon || "/pwa/icon/192.png",
    badge: data.badge || "/pwa/icon/badge.png",
    tag: data.tag || ("notif-" + Date.now()),
    renotify: true,
    silent: false,
    vibrate: [180, 80, 180],
    data: { url: data.url || "/notifications/", id: data.id || null },
    timestamp: Date.now(),
  };
  event.waitUntil((async () => {
    await self.registration.showNotification(title, options);
    if (typeof data.unread === "number" && self.navigator && "setAppBadge" in self.navigator) {
      try { data.unread > 0 ? await self.navigator.setAppBadge(data.unread) : await self.navigator.clearAppBadge(); } catch (e) { /* not supported here */ }
    }
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    open.forEach((c) => c.postMessage({
      type: "push", unread: data.unread,
      notification: { id: data.id, title: title, body: data.body || "", url: data.url || "/notifications/" },
    }));
  })());
});

// Tapping the notification opens the app on the right page (the link also marks it as read).
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/notifications/";
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of all) {
      if ("focus" in c) {
        await c.focus();
        if ("navigate" in c) { try { await c.navigate(url); } catch (e) { /* ignore */ } }
        return;
      }
    }
    if (self.clients.openWindow) await self.clients.openWindow(url);
  })());
});
