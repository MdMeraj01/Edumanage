// Confirmation modal: any button with data-confirm opens the shared modal and,
// on "Yes", submits the form given by data-form (a form id) or its own parent form.

// Confirmation modal
document.addEventListener("DOMContentLoaded", function () {
  var modalEl = document.getElementById("confirmModal");
  if (!modalEl || !window.bootstrap) return;

  var modal = new bootstrap.Modal(modalEl);
  var pendingForm = null;
  var pendingButton = null;

  document.querySelectorAll("[data-confirm]").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.preventDefault();

      pendingForm = btn.closest("form");
      pendingButton = btn;

      modalEl.querySelector(".modal-title").textContent =
        btn.dataset.title || "Are you sure?";

      modalEl.querySelector(".modal-body").textContent =
        btn.dataset.confirm;

      var ok = modalEl.querySelector("[data-ok]");
      ok.textContent = btn.dataset.okLabel || "Yes, continue";
      ok.className = "btn " + (btn.dataset.okClass || "btn-danger");

      modal.show();
    });
  });

  modalEl.querySelector("[data-ok]").addEventListener("click", function () {
    if (pendingForm && pendingButton) {
      pendingForm.requestSubmit(pendingButton);
    }

    pendingForm = null;
    pendingButton = null;
    modal.hide();
  });

  // Prefetch internal navigation pages on hover/touch for near-instant clicks
  var prefetched = new Set();
  function prefetchUrl(a) {
    if (!a || !a.href || a.target || a.hasAttribute("download") || a.dataset.confirm) return;
    if (prefetched.size >= 24 || prefetched.has(a.href)) return;
    try {
      var u = new URL(a.href, location.href);
      if (u.origin !== location.origin || u.pathname === location.pathname) return;
      if (/\.(pdf|xlsx|csv|zip)$/i.test(u.pathname) || /logout|delete/i.test(u.pathname)) return;
      prefetched.add(a.href);
      var l = document.createElement("link");
      l.rel = "prefetch";
      l.href = a.href;
      document.head.appendChild(l);
    } catch (e) {}
  }
  document.addEventListener("pointerover", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) prefetchUrl(a);
  }, { passive: true });
  document.addEventListener("touchstart", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (a) prefetchUrl(a);
  }, { passive: true });

  // Auto-download files/PDFs 3 seconds after opening preview tab across the management system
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
});
