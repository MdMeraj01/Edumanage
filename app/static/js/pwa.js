/* App install, notification permission, real-time bell and the number on the app icon.
   Works on Android (Chrome / Edge / Samsung), iPhone and iPad (Safari, once added to the Home Screen), Windows and Mac. */
(function () {
  "use strict";

  var body = document.body;
  var userId = body.getAttribute("data-user-id");                 // set only on signed-in pages
  var csrfMeta = document.querySelector('meta[name="csrf-token"]');
  var csrf = csrfMeta ? csrfMeta.getAttribute("content") : "";
  var ua = navigator.userAgent || "";
  var isIOS = /iphone|ipad|ipod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  var standalone = (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || window.navigator.standalone === true;
  var hasSW = "serviceWorker" in navigator;
  var hasPush = hasSW && "PushManager" in window && "Notification" in window;
  var installEvent = null;
  var registration = null;
  var serverPush = null;                                          // {enabled, key}
  var DAY = 24 * 60 * 60 * 1000;

  function store(key, value) { try { if (value === undefined) { return localStorage.getItem(key); } localStorage.setItem(key, value); } catch (e) { return null; } }
  function recently(key, days) { var t = Number(store(key) || 0); return t && (Date.now() - t) < days * DAY; }

  function api(path, method, payload) {
    var opts = { method: method || "GET", credentials: "same-origin", headers: { "Accept": "application/json" } };
    if (payload !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(payload); }
    if (opts.method !== "GET") { opts.headers["X-CSRFToken"] = csrf; }
    return fetch(path, opts).then(function (r) { return r.json().catch(function () { return {}; }); });
  }

  function keyToBytes(base64) {
    var pad = "=".repeat((4 - base64.length % 4) % 4);
    var raw = atob((base64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) { out[i] = raw.charCodeAt(i); }
    return out;
  }

  // ---------------------------------------------------------------- number on the app icon and on the bell
  function setBadge(n) {
    try {
      if ("setAppBadge" in navigator) { if (n > 0) { navigator.setAppBadge(n); } else { navigator.clearAppBadge(); } }
    } catch (e) { /* not supported */ }
  }
  var shownCount = Number(body.getAttribute("data-unread") || 0);
  function showCount(n) {
    shownCount = n;
    document.querySelectorAll(".js-bell-badge").forEach(function (el) {
      el.textContent = n > 99 ? "99+" : String(n);
      el.hidden = !(n > 0);
    });
    document.querySelectorAll(".js-bell").forEach(function (el) {
      el.setAttribute("aria-label", n > 0 ? "Notifications (" + n + " unread)" : "Notifications");
    });
    setBadge(n);
  }

  // ---------------------------------------------------------------- small pop-up for new items while the app is open
  function toast(n) {
    if (!n || !n.title) { return; }
    var box = document.getElementById("toastBox");
    if (!box) { return; }
    var a = document.createElement("a");
    a.className = "em-toast";
    a.href = n.url || "/notifications/";
    var t = document.createElement("strong"); t.textContent = n.title; a.appendChild(t);
    if (n.body) { var p = document.createElement("span"); p.textContent = n.body; a.appendChild(p); }
    box.appendChild(a);
    setTimeout(function () { a.classList.add("out"); setTimeout(function () { a.remove(); }, 400); }, 6000);
  }
  var lastToastId = 0;
  function announce(n) {
    if (!n || !n.id || n.id <= lastToastId) { return; }
    lastToastId = n.id;
    toast(n);
  }

  // ---------------------------------------------------------------- keep the bell fresh without doubling initial page-load DB hits
  var baseline = false;
  var lastPollAt = Date.now();
  function poll() {
    if (!userId || document.hidden) { return; }
    lastPollAt = Date.now();
    fetch("/notifications/count", { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) { return; }
        if (!baseline) { baseline = true; lastToastId = d.latest ? d.latest.id : 0; }
        else if (d.unread > shownCount && d.latest) { announce(d.latest); }
        showCount(d.unread);
      }).catch(function () { /* offline */ });
  }

  // ---------------------------------------------------------------- push state
  function permission() { return hasPush ? Notification.permission : "unsupported"; }

  function currentSubscription() {
    if (!registration) { return Promise.resolve(null); }
    return registration.pushManager.getSubscription();
  }

  function state() {
    if (!hasPush) { return Promise.resolve(isIOS && !standalone ? "ios-install" : "unsupported"); }
    if (isIOS && !standalone) { return Promise.resolve("ios-install"); }
    if (serverPush && !serverPush.enabled) { return Promise.resolve("server-off"); }
    var p = permission();
    if (p === "denied") { return Promise.resolve("denied"); }
    if (p === "default") { return Promise.resolve("default"); }
    return currentSubscription().then(function (s) { return s ? "on" : "granted-off"; });
  }

  function syncToServer(sub, force) {
    if (!userId || !sub) { return Promise.resolve(); }
    var mark = userId + "|" + sub.endpoint;
    if (!force) {
      try {
        var raw = sessionStorage.getItem("edu.pushSynced");
        if (raw) {
          var parts = raw.split("@");
          if (parts[0] === mark && parts[1] && (Date.now() - Number(parts[1])) < 5 * 60 * 1000) {
            return Promise.resolve();
          }
        }
      } catch (e) {}
    }
    return api("/push/subscribe", "POST", sub.toJSON()).then(function (res) {
      if (res && res.ok) { try { sessionStorage.setItem("edu.pushSynced", mark + "@" + Date.now()); } catch (e) {} }
    });
  }

  function subscribe(force) {
    return navigator.serviceWorker.ready.then(function (reg) {
      registration = reg;
      return reg.pushManager.getSubscription().then(function (existing) {
        return existing || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(serverPush.key) });
      });
    }).then(function (sub) { return syncToServer(sub, force).then(function () { return sub; }); });
  }

  // Ask the person (must come from a tap), then subscribe this device. Returns "on" or the reason it did not work.
  // The permission question is asked FIRST and straight from the tap, because iPhone only allows it that way.
  function askPermission() {
    return new Promise(function (resolve) {
      var r = Notification.requestPermission(resolve);
      if (r && typeof r.then === "function") { r.then(resolve); }
    });
  }
  function enable() {
    if (!hasPush) { return state(); }
    if (isIOS && !standalone) { return Promise.resolve("ios-install"); }
    if (serverPush && !serverPush.enabled) { return Promise.resolve("server-off"); }
    if (permission() === "denied") { return Promise.resolve("denied"); }
    var ask = permission() === "granted" ? Promise.resolve("granted") : askPermission();
    return ask.then(function (result) {
      if (result !== "granted") { return result === "denied" ? "denied" : "default"; }
      return subscribe().then(function () { showCount(shownCount); return "on"; });
    });
  }

  function disable() {
    return currentSubscription().then(function (sub) {
      if (!sub) { return "default"; }
      var endpoint = sub.endpoint;
      return sub.unsubscribe().then(function () { try { sessionStorage.removeItem("edu.pushSynced"); } catch (e) {} return api("/push/unsubscribe", "POST", { endpoint: endpoint }); }).then(function () { return "granted-off"; });
    });
  }

  // ---------------------------------------------------------------- the first-open question
  function showPrompt(id) {
    var el = document.getElementById(id);
    if (!el || !window.bootstrap) { return; }
    window.bootstrap.Modal.getOrCreateInstance(el).show();
  }
  function maybePrompt() {
    if (!userId) { return; }
    state().then(function (s) {
      if (s === "default" && !recently("edu.pushLater", 3)) { setTimeout(function () { showPrompt("pushPrompt"); }, 1200); }
      else if (s === "ios-install" && !recently("edu.iosTip", 5)) { setTimeout(function () { showPrompt("iosPrompt"); }, 1200); }
      else if (s === "on" || s === "granted-off") { if (serverPush && serverPush.enabled) { subscribe().catch(function () { }); } }
    });
  }

  // ---------------------------------------------------------------- install button
  function installable() { return !!installEvent && !standalone; }
  function install() {
    if (!installEvent) { return Promise.resolve(false); }
    installEvent.prompt();
    return installEvent.userChoice.then(function (c) { installEvent = null; refreshUI(); return c.outcome === "accepted"; });
  }
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault(); installEvent = e; refreshUI();
    document.dispatchEvent(new CustomEvent("em:install-ready", { detail: { installable: true } }));
    var bar = document.getElementById("installBar");
    if (bar && !recently("edu.installLater", 7)) { bar.hidden = false; }
  });
  window.addEventListener("appinstalled", function () {
    installEvent = null; var bar = document.getElementById("installBar"); if (bar) { bar.hidden = true; }
    document.dispatchEvent(new CustomEvent("em:installed"));
    refreshUI();
  });

  // ---------------------------------------------------------------- settings page (and any button with these attributes)
  var TEXT = {
    "on": "Notifications are ON for this device.",
    "granted-off": "Allowed, but not switched on for this device yet.",
    "default": "Notifications are OFF. Turn them on to get updates the moment they happen.",
    "denied": "Notifications are blocked. Open your phone or browser settings for this app and allow them.",
    "ios-install": "On iPhone and iPad, first add this app to your Home Screen (see below), then open it from there and turn notifications on.",
    "unsupported": "This browser cannot show notifications. Try Chrome, Edge or Safari (iPhone: add to Home Screen first).",
    "server-off": "The institute has not switched push notifications on yet. You still see everything in the bell."
  };
  function refreshUI() {
    state().then(function (s) {
      document.querySelectorAll("[data-push-state-text]").forEach(function (el) { el.textContent = TEXT[s] || ""; });
      document.querySelectorAll("[data-push-enable]").forEach(function (el) { el.hidden = !(s === "default" || s === "granted-off"); });
      document.querySelectorAll("[data-push-disable]").forEach(function (el) { el.hidden = s !== "on"; });
      document.querySelectorAll("[data-push-test]").forEach(function (el) { el.hidden = s !== "on"; });
      document.querySelectorAll("[data-ios-help]").forEach(function (el) { el.hidden = !isIOS || standalone; });
      document.querySelectorAll("[data-install-app]").forEach(function (el) { el.hidden = !installable(); });
      document.querySelectorAll("[data-installed-note]").forEach(function (el) { el.hidden = !standalone; });
    });
  }
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-push-enable],[data-push-disable],[data-push-test],[data-install-app],#pushAllow,#pushLater,#iosOk,#installYes,#installNo");
    if (!t) { return; }
    var id = t.id;
    if (t.hasAttribute("data-push-enable") || id === "pushAllow") {
      e.preventDefault();
      t.disabled = true;
      enable().then(function (s) {
        t.disabled = false;
        var el = document.getElementById("pushPrompt");
        if (el && window.bootstrap) { window.bootstrap.Modal.getOrCreateInstance(el).hide(); }
        if (s === "on") { api("/push/test", "POST", {}); toast({ title: "Notifications are on", body: "You will see updates here the moment they happen." }); }
        refreshUI();
      });
    } else if (id === "pushLater") { store("edu.pushLater", String(Date.now())); }
    else if (id === "iosOk") { store("edu.iosTip", String(Date.now())); }
    else if (t.hasAttribute("data-push-disable")) { e.preventDefault(); disable().then(refreshUI); }
    else if (t.hasAttribute("data-push-test")) {
      e.preventDefault();
      t.disabled = true;
      subscribe(true).catch(function () { }).then(function () { return api("/push/test", "POST", {}); }).then(function (res) {
        t.disabled = false;
        toast({ title: "Test sent", body: (res && res.devices === 0) ? "No subscribed device found — tap Turn on notifications first." : "It should appear in a moment." });
        refreshUI();
      });
    }
    else if (t.hasAttribute("data-install-app") || id === "installYes") { e.preventDefault(); install(); var bar = document.getElementById("installBar"); if (bar) { bar.hidden = true; } }
    else if (id === "installNo") { store("edu.installLater", String(Date.now())); var b2 = document.getElementById("installBar"); if (b2) { b2.hidden = true; } }
  });

  // ---------------------------------------------------------------- sign-out: detach this phone first, so the next person
  // who signs in on it never receives this person's notifications
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.action || !/\/logout$/.test(form.action) || form.dataset.detached) { return; }
    if (!registration) { return; }
    e.preventDefault();
    form.dataset.detached = "1";
    var done = function () { try { setBadge(0); form.submit(); } catch (err) { form.submit(); } };
    var timer = setTimeout(done, 1500);
    currentSubscription().then(function (sub) {
      if (!sub) { return null; }
      try { sessionStorage.removeItem("edu.pushSynced"); } catch (e) {}
      return api("/push/unsubscribe", "POST", { endpoint: sub.endpoint });
    }).catch(function () { }).then(function () { clearTimeout(timer); done(); });
  }, true);

  // ---------------------------------------------------------------- start
  function fetchPushKey() {
    if (!userId) return Promise.resolve(null);
    try {
      var cached = sessionStorage.getItem("edu.pushKey");
      if (cached) return Promise.resolve(JSON.parse(cached));
    } catch (e) {}
    return api("/push/key").then(function (info) {
      if (info && typeof info === "object") {
        try { sessionStorage.setItem("edu.pushKey", JSON.stringify(info)); } catch (e) {}
      }
      return info;
    });
  }
  if (hasSW) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(function (reg) { registration = reg; return navigator.serviceWorker.ready; })
      .then(function (reg) { registration = reg; return fetchPushKey(); })
      .then(function (info) { serverPush = info; refreshUI(); maybePrompt(); })
      .catch(function () { refreshUI(); });
    navigator.serviceWorker.addEventListener("message", function (e) {
      var d = e.data || {};
      if (d.type === "push") { if (typeof d.unread === "number") { showCount(d.unread); } announce(d.notification); }
    });
  } else { refreshUI(); }

  document.addEventListener("em:unread", function (e) {
    if (e.detail && typeof e.detail.count === "number") showCount(e.detail.count);
  });

  if (userId) {
    showCount(shownCount);
    setInterval(poll, 5000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && (Date.now() - lastPollAt) >= 1500) { poll(); }
    });
    window.addEventListener("focus", function () {
      if (!document.hidden && (Date.now() - lastPollAt) >= 1500) { poll(); }
    });
  }

  window.EduApp = { enable: enable, disable: disable, state: state, install: install, installable: installable, isIOS: function () { return isIOS; }, isStandalone: function () { return standalone; }, setBadge: setBadge };
})();
