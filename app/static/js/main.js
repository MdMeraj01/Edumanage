// Confirmation modal (event-delegated), instant soft navigation + hover/touch prefetch, and auto PDF download helper.
(function () {
  "use strict";

  var modal = null;
  var pendingForm = null;
  var pendingButton = null;

  function ensureModal() {
    if (modal) return modal;
    var modalEl = document.getElementById("confirmModal");
    if (!modalEl || !window.bootstrap) return null;
    modal = new bootstrap.Modal(modalEl);
    var okBtn = modalEl.querySelector("[data-ok]");
    if (okBtn) {
      okBtn.addEventListener("click", function () {
        if (pendingForm && pendingButton) pendingForm.requestSubmit(pendingButton);
        pendingForm = null;
        pendingButton = null;
        modal.hide();
      });
    }
    return modal;
  }

  document.addEventListener("click", function (e) {
    var btn = e.target && e.target.closest ? e.target.closest("[data-confirm]") : null;
    if (!btn) return;
    var m = ensureModal();
    var modalEl = document.getElementById("confirmModal");
    if (!m || !modalEl) return;
    e.preventDefault();
    pendingForm = btn.closest("form");
    pendingButton = btn;
    modalEl.querySelector(".modal-title").textContent = btn.dataset.title || "Are you sure?";
    modalEl.querySelector(".modal-body").textContent = btn.dataset.confirm;
    var ok = modalEl.querySelector("[data-ok]");
    ok.textContent = btn.dataset.okLabel || "Yes, continue";
    ok.className = "btn " + (btn.dataset.okClass || "btn-danger");
    m.show();
  });

  // ---------------------------------------------------------------- Instant prefetch + soft navigation
  var CACHE_TTL_MS = 30000;
  var MAX_CACHE = 16;
  var pageCache = new Map(); // url -> { at, promise }
  var loadedExternalScripts = new Set();
  var activeNavController = null;
  var navSeq = 0;

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("script[src]").forEach(function (s) {
      try { loadedExternalScripts.add(new URL(s.src, location.href).href); } catch (e) {}
    });
    if (!history.state || !history.state.emNav) {
      try { history.replaceState({ emNav: true, url: location.href }, "", location.href); } catch (e) {}
    }
  });

  function isSoftNavLink(a) {
    if (!a || !a.href || a.target || a.hasAttribute("download") || a.hasAttribute("data-confirm") || a.hasAttribute("data-no-nav")) return false;
    if (!document.querySelector(".shell") || !a.closest(".shell")) return false;
    var rawHref = a.getAttribute("href") || "";
    if (!rawHref || rawHref.charAt(0) === "#" || rawHref.indexOf("javascript:") === 0) return false;
    if (a.hasAttribute("data-bs-toggle")) return false;
    try {
      var u = new URL(a.href, location.href);
      if (u.origin !== location.origin) return false;
      if (u.pathname === location.pathname && u.search === location.search && u.hash) return false;
      if (/\.(pdf|xlsx|csv|zip|png|jpe?g|webp)$/i.test(u.pathname)) return false;
      if (/\/(logout|delete|file|files\/\d+|download|bill|photo|id-card-photo)$/i.test(u.pathname)) return false;
      if (u.pathname.indexOf("/verify/") === 0) return false;
      return true;
    } catch (e) { return false; }
  }

  function fetchPageHtml(url, signal) {
    var now = Date.now();
    var hit = pageCache.get(url);
    if (hit && (now - hit.at) < CACHE_TTL_MS) return hit.promise;
    if (pageCache.size >= MAX_CACHE) {
      var firstKey = pageCache.keys().next().value;
      if (firstKey) pageCache.delete(firstKey);
    }
    var p = fetch(url, {
      credentials: "same-origin",
      headers: { "X-Requested-With": "em-nav" },
      signal: signal,
    }).then(function (resp) {
      var ct = (resp.headers.get("content-type") || "").toLowerCase();
      if (!resp.ok || ct.indexOf("text/html") === -1) return { fallbackUrl: resp.url || url };
      return resp.text().then(function (html) { return { html: html, finalUrl: resp.url || url }; });
    }).catch(function (err) {
      pageCache.delete(url);
      throw err;
    });
    pageCache.set(url, { at: now, promise: p });
    return p;
  }

  function warmUrl(a) {
    if (!isSoftNavLink(a)) return;
    if (a.href === location.href) return;
    fetchPageHtml(a.href).catch(function () {});
  }

  document.addEventListener("pointerdown", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) warmUrl(a);
  }, { passive: true });
  document.addEventListener("touchstart", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) warmUrl(a);
  }, { passive: true });
  document.addEventListener("focusin", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) warmUrl(a);
  });

  // Clear cached prefetches whenever any mutation form is submitted
  document.addEventListener("submit", function () { pageCache.clear(); });

  function setProgress(pct, show) {
    var bar = document.getElementById("em-nav-progress");
    if (!bar) return;
    bar.classList.toggle("active", !!show);
    bar.style.transform = "scaleX(" + pct + ")";
  }

  function closeMobileSidebar() {
    var sb = document.getElementById("sidebar");
    if (sb && sb.classList.contains("show") && window.bootstrap) {
      var inst = bootstrap.Offcanvas.getInstance(sb);
      if (inst) inst.hide();
    }
  }

  function runScriptsIn(container) {
    if (!container) return Promise.resolve();
    var scripts = Array.prototype.slice.call(container.querySelectorAll("script"));
    var chain = Promise.resolve();
    scripts.forEach(function (oldScript) {
      chain = chain.then(function () {
        if (oldScript.src) {
          var absSrc = "";
          try { absSrc = new URL(oldScript.src, location.href).href; } catch (e) { absSrc = oldScript.src; }
          var isReusable = /\/static\/js\/(charts|richtext)\.js/i.test(absSrc);
          if (loadedExternalScripts.has(absSrc) && !isReusable) return;
          loadedExternalScripts.add(absSrc);
          return new Promise(function (resolve) {
            var s = document.createElement("script");
            s.src = absSrc;
            s.onload = resolve;
            s.onerror = resolve;
            document.body.appendChild(s);
          });
        }
        var inline = document.createElement("script");
        inline.textContent = oldScript.textContent;
        document.body.appendChild(inline);
        inline.remove();
      });
    });
    return chain;
  }

  function syncSidebar(doc) {
    var activeMap = new Set();
    doc.querySelectorAll(".sidebar .nav-link.active").forEach(function (el) {
      activeMap.add(el.getAttribute("href"));
    });
    document.querySelectorAll(".sidebar .nav-link").forEach(function (el) {
      var on = activeMap.has(el.getAttribute("href"));
      el.classList.toggle("active", on);
      if (on) el.setAttribute("aria-current", "page");
      else el.removeAttribute("aria-current");
    });
  }

  function softNavigate(url, pushHistory) {
    if (url === location.href) pageCache.delete(url);
    if (activeNavController) {
      try { activeNavController.abort(); } catch (e) {}
    }
    var mySeq = ++navSeq;
    activeNavController = typeof AbortController !== "undefined" ? new AbortController() : null;
    var mainEl = document.querySelector("main.content");

    closeMobileSidebar();
    setProgress(0.35, true);
    if (mainEl) mainEl.classList.add("is-loading");

    fetchPageHtml(url, activeNavController ? activeNavController.signal : undefined)
      .then(function (res) {
        if (mySeq !== navSeq) return;
        if (!res || res.fallbackUrl || !res.html) {
          location.href = (res && res.fallbackUrl) || url;
          return;
        }
        var doc = new DOMParser().parseFromString(res.html, "text/html");
        var nextShell = doc.querySelector(".shell");
        var nextMain = doc.querySelector("main.content");
        if (!nextShell || !nextMain || !mainEl) {
          location.href = res.finalUrl || url;
          return;
        }

        setProgress(0.8, true);
        document.title = doc.title || document.title;

        var curTitle = document.querySelector(".page-title");
        var nextTitle = doc.querySelector(".page-title");
        if (curTitle && nextTitle) curTitle.innerHTML = nextTitle.innerHTML;

        mainEl.innerHTML = nextMain.innerHTML;
        mainEl.classList.remove("is-loading");
        syncSidebar(doc);

        var unreadRaw = doc.body ? doc.body.getAttribute("data-unread") : null;
        if (unreadRaw !== null && unreadRaw !== "") {
          var count = Number(unreadRaw);
          if (!isNaN(count)) document.dispatchEvent(new CustomEvent("em:unread", { detail: { count: count } }));
        }

        var finalUrl = res.finalUrl || url;
        if (pushHistory) {
          try { history.pushState({ emNav: true, url: finalUrl }, "", finalUrl); } catch (e) {}
        }
        window.scrollTo(0, 0);

        var nextScripts = doc.getElementById("em-page-scripts");
        var curScripts = document.getElementById("em-page-scripts");
        if (curScripts) curScripts.innerHTML = nextScripts ? nextScripts.innerHTML : "";

        return runScriptsIn(mainEl).then(function () {
          return runScriptsIn(curScripts);
        });
      })
      .catch(function (err) {
        if (err && err.name === "AbortError") return;
        location.href = url;
      })
      .finally(function () {
        if (mySeq !== navSeq) return;
        if (mainEl) mainEl.classList.remove("is-loading");
        setProgress(1, true);
        setTimeout(function () { if (mySeq === navSeq) setProgress(0, false); }, 180);
      });
  }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!isSoftNavLink(a)) return;
    e.preventDefault();
    softNavigate(a.href, true);
  });

  window.addEventListener("popstate", function (e) {
    if (!document.querySelector(".shell")) return;
    var target = (e.state && e.state.url) || location.href;
    pageCache.delete(target);
    softNavigate(target, false);
  });

  // ---------------------------------------------------------------- Auto-download files/PDFs after opening preview tab
  function isAutoDownloadLink(a) {
    if (!a || !a.href || a.hasAttribute("download")) return false;
    if (a.hasAttribute("data-no-auto-download")) return false;
    try {
      var u = new URL(a.href, location.href);
      if (u.origin !== location.origin) return false;
      if (a.hasAttribute("data-auto-download")) return true;
      return /\.pdf$/i.test(u.pathname) || /\/(file|files\/\d+|download|bill)$/i.test(u.pathname);
    } catch (e) { return false; }
  }

  function showDlNote(msg) {
    var box = document.getElementById("toastBox");
    if (!box) {
      box = document.createElement("div");
      box.id = "toastBox";
      box.className = "em-toast-box";
      document.body.appendChild(box);
    }
    var note = document.createElement("div");
    note.className = "em-toast";
    note.innerHTML = '<strong>Downloading file</strong><span></span>';
    note.querySelector("span").textContent = msg;
    box.appendChild(note);
    return note;
  }

  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!isAutoDownloadLink(a)) return;
    var targetUrl = a.href;
    var note = showDlNote("Opened preview — downloading automatically in 3s…");
    var sec = 3;
    var iv = setInterval(function () {
      sec -= 1;
      if (sec > 0 && note && note.isConnected) {
        note.querySelector("span").textContent = "Opened preview — downloading automatically in " + sec + "s…";
      }
    }, 1000);
    setTimeout(function () {
      clearInterval(iv);
      if (note && note.isConnected) {
        note.querySelector("span").textContent = "Starting download…";
        setTimeout(function () { note.classList.add("out"); setTimeout(function () { note.remove(); }, 400); }, 1800);
      }
      try {
        var u = new URL(targetUrl, location.origin);
        u.searchParams.set("download", "1");
        var frame = document.createElement("iframe");
        frame.style.display = "none";
        frame.setAttribute("aria-hidden", "true");
        frame.src = u.toString();
        document.body.appendChild(frame);
        setTimeout(function () { frame.remove(); }, 30000);
      } catch (err) {}
    }, 3000);
  });
})();
