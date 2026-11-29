/* Public website: mobile menu, picture viewer, small fade-in. */
(function () {
  "use strict";
  var burger = document.getElementById("burger");
  var menu = document.getElementById("menu");
  if (burger && menu) {
    burger.addEventListener("click", function () {
      var open = menu.classList.toggle("open");
      burger.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  // picture viewer for gallery photos: <a data-lightbox href="big.jpg" data-caption="...">
  var links = Array.prototype.slice.call(document.querySelectorAll("a[data-lightbox]"));
  if (links.length) {
    var box = document.createElement("div");
    box.className = "lightbox";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "Picture viewer");
    box.innerHTML = '<button class="x" aria-label="Close">&times;</button><button class="prev" aria-label="Previous">&#8249;</button><img alt=""><button class="next" aria-label="Next">&#8250;</button><div class="cap"></div>';
    document.body.appendChild(box);
    var big = box.querySelector("img"), cap = box.querySelector(".cap"), at = 0;
    var show = function (i) {
      at = (i + links.length) % links.length;
      big.src = links[at].getAttribute("href");
      big.alt = links[at].getAttribute("data-caption") || "";
      cap.textContent = links[at].getAttribute("data-caption") || "";
      box.classList.add("open");
    };
    var hide = function () { box.classList.remove("open"); big.src = ""; };
    links.forEach(function (a, i) { a.addEventListener("click", function (e) { e.preventDefault(); show(i); }); });
    box.querySelector(".x").addEventListener("click", hide);
    box.querySelector(".prev").addEventListener("click", function () { show(at - 1); });
    box.querySelector(".next").addEventListener("click", function () { show(at + 1); });
    box.addEventListener("click", function (e) { if (e.target === box) { hide(); } });
    document.addEventListener("keydown", function (e) {
      if (!box.classList.contains("open")) { return; }
      if (e.key === "Escape") { hide(); } else if (e.key === "ArrowLeft") { show(at - 1); } else if (e.key === "ArrowRight") { show(at + 1); }
    });
  }

  // sticky header scroll polish
  var hdr = document.querySelector(".site-header");
  if (hdr) {
    var onScroll = function () { hdr.classList.toggle("scrolled", window.scrollY > 12); };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
  }

  // fade-in on scroll with sibling stagger (content stays visible if browser lacks IO)
  document.querySelectorAll(".section-head, .faq details, .stats-grid > div").forEach(function (el) { el.classList.add("rv"); });
  document.querySelectorAll(".grid, .stats-grid, .faq").forEach(function (wrap) {
    Array.prototype.forEach.call(wrap.querySelectorAll(":scope > .rv"), function (child, idx) {
      child.style.setProperty("--rv-d", ((idx % 4) * 75) + "ms");
    });
  });
  var items = document.querySelectorAll(".rv");
  if ("IntersectionObserver" in window && items.length) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { threshold: 0.08 });
    items.forEach(function (el) { io.observe(el); });
  } else { items.forEach(function (el) { el.classList.add("in"); }); }

  // smooth count-up for numeric stats when scrolled into view
  var statNums = document.querySelectorAll(".stats-grid b");
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduceMotion && "IntersectionObserver" in window && statNums.length) {
    var countUp = function (el) {
      var raw = (el.textContent || "").trim();
      var m = raw.match(/^([^\d]*)(\d[\d,]*)([^\d]*)$/);
      if (!m) { return; }
      var target = parseInt(m[2].replace(/,/g, ""), 10);
      if (!target || target <= 0) { return; }
      var useCommas = m[2].indexOf(",") !== -1, start = null, dur = 850;
      var step = function (ts) {
        if (!start) { start = ts; }
        var p = Math.min(1, (ts - start) / dur), eased = 1 - Math.pow(1 - p, 3);
        var val = Math.round(target * eased);
        el.textContent = m[1] + (useCommas ? val.toLocaleString() : String(val)) + m[3];
        if (p < 1) { requestAnimationFrame(step); } else { el.textContent = raw; }
      };
      requestAnimationFrame(step);
    };
    var statsBar = document.querySelector(".stats");
    if (statsBar) {
      var sio = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { if (e.isIntersecting) { statNums.forEach(countUp); sio.disconnect(); } });
      }, { threshold: 0.25 });
      sio.observe(statsBar);
    }
  }

  // Prefetch public pages on hover/touch for instant navigation
  var prefetched = new Set();
  function prefetch(a) {
    if (!a || !a.href || a.target || a.hasAttribute("data-lightbox") || prefetched.size >= 20 || prefetched.has(a.href)) { return; }
    try {
      var u = new URL(a.href, location.href);
      if (u.origin !== location.origin || u.pathname === location.pathname) { return; }
      prefetched.add(a.href);
      var l = document.createElement("link");
      l.rel = "prefetch";
      l.href = a.href;
      document.head.appendChild(l);
    } catch (e) {}
  }
  document.addEventListener("pointerover", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) { prefetch(a); }
  }, { passive: true });
  document.addEventListener("touchstart", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) { prefetch(a); }
  }, { passive: true });
})();
