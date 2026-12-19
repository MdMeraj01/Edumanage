/* Automatic background image compressor: shrinks MB phone photos to crisp KB before upload. */
(function () {
  var ALLOWED_EXT = /\.(jpe?g|png|webp)$/i;
  var pendingByForm = new WeakMap();

  function isImageInput(input) {
    if (!input || input.type !== "file" || input.dataset.noCompress === "1") return false;
    var acc = (input.getAttribute("accept") || "").toLowerCase();
    return acc.indexOf("image/") !== -1 || acc.indexOf(".jpg") !== -1 || acc.indexOf(".png") !== -1;
  }

  function formatSize(bytes) {
    if (bytes >= 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + " MB";
    return Math.max(1, Math.round(bytes / 1024)) + " KB";
  }

  function targetConfig(input) {
    var form = input.closest("form");
    var isSite = (location.pathname.indexOf("/cms") !== -1) || (form && (form.action || "").indexOf("/cms") !== -1);
    var maxPx = parseInt(input.dataset.maxPx || (isSite ? "1500" : "900"), 10);
    var targetKb = parseInt(input.dataset.targetKb || (isSite ? "320" : "180"), 10);
    var minTriggerBytes = parseInt(input.dataset.minBytes || String(200 * 1024), 10);
    return { maxPx: maxPx, targetBytes: targetKb * 1024, minTriggerBytes: minTriggerBytes };
  }

  function statusNode(input) {
    var next = input.nextElementSibling;
    while (next && next.classList && next.classList.contains("invalid-feedback")) {
      next = next.nextElementSibling;
    }
    if (next && next.dataset && next.dataset.compressNote === "1") return next;
    var el = document.createElement("div");
    el.className = "form-text text-success";
    el.dataset.compressNote = "1";
    input.insertAdjacentElement("afterend", el);
    return el;
  }

  function canvasToBlob(canvas, mime, quality) {
    return new Promise(function (resolve) {
      if (canvas.toBlob) {
        canvas.toBlob(function (b) { resolve(b); }, mime, quality);
      } else {
        resolve(null);
      }
    });
  }

  async function decodeImage(file) {
    if (typeof createImageBitmap === "function") {
      try {
        return await createImageBitmap(file, { imageOrientation: "from-image" });
      } catch (e) {
        try { return await createImageBitmap(file); } catch (e2) {}
      }
    }
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function () { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = function (err) { URL.revokeObjectURL(url); reject(err); };
      img.src = url;
    });
  }

  function canvasHasTransparency(ctx, w, h) {
    try {
      var data = ctx.getImageData(0, 0, w, h).data;
      for (var i = 3; i < data.length; i += 16) {
        if (data[i] < 250) return true;
      }
    } catch (e) {}
    return false;
  }

  async function compressOne(file, cfg) {
    if (!file || !file.type) return file;
    if (file.type.indexOf("image/") !== 0 && !ALLOWED_EXT.test(file.name || "")) return file;
    if (file.size <= cfg.minTriggerBytes) return file;

    var bmp = null;
    try {
      bmp = await decodeImage(file);
      var sw = bmp.width || bmp.naturalWidth;
      var sh = bmp.height || bmp.naturalHeight;
      if (!sw || !sh) return file;

      var scale = Math.min(1, cfg.maxPx / Math.max(sw, sh));
      var tw = Math.max(1, Math.round(sw * scale));
      var th = Math.max(1, Math.round(sh * scale));

      var canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      var ctx = canvas.getContext("2d");
      if (!ctx) return file;
      ctx.drawImage(bmp, 0, 0, tw, th);

      var keepAlpha = file.type === "image/png" && canvasHasTransparency(ctx, tw, th);
      var bestBlob = null;
      if (keepAlpha) {
        bestBlob = await canvasToBlob(canvas, "image/png");
      } else {
        var quals = [0.84, 0.74, 0.64, 0.54];
        for (var i = 0; i < quals.length; i++) {
          var b = await canvasToBlob(canvas, "image/jpeg", quals[i]);
          if (!b) continue;
          bestBlob = b;
          if (b.size <= cfg.targetBytes) break;
        }
      }

      if (!bestBlob || bestBlob.size >= file.size) return file;
      var outName = keepAlpha
        ? (file.name || "photo.png").replace(/\.[^.]+$/, "") + ".png"
        : (file.name || "photo.jpg").replace(/\.[^.]+$/, "") + ".jpg";
      var outType = keepAlpha ? "image/png" : "image/jpeg";
      return new File([bestBlob], outName, { type: outType, lastModified: Date.now() });
    } catch (e) {
      return file;
    } finally {
      if (bmp && typeof bmp.close === "function") {
        try { bmp.close(); } catch (e) {}
      }
    }
  }

  async function processInput(input) {
    if (!input.files || !input.files.length || typeof DataTransfer === "undefined") return;
    var originals = Array.prototype.slice.call(input.files);
    var cfg = targetConfig(input);
    var note = statusNode(input);
    var origTotal = originals.reduce(function (s, f) { return s + (f.size || 0); }, 0);
    if (origTotal > cfg.minTriggerBytes) {
      note.textContent = "Optimizing photo (" + formatSize(origTotal) + ")...";
    } else {
      note.textContent = "";
    }

    var outFiles = [];
    for (var i = 0; i < originals.length; i++) {
      outFiles.push(await compressOne(originals[i], cfg));
    }

    var dt = new DataTransfer();
    outFiles.forEach(function (f) { dt.items.add(f); });
    input.files = dt.files;

    var finalTotal = outFiles.reduce(function (s, f) { return s + (f.size || 0); }, 0);
    if (finalTotal < origTotal && origTotal > cfg.minTriggerBytes) {
      note.textContent = "Ready: " + formatSize(origTotal) + " \u2192 " + formatSize(finalTotal);
    } else {
      note.textContent = "";
    }
  }

  document.addEventListener("change", function (e) {
    var input = e.target;
    if (!isImageInput(input)) return;
    var form = input.closest("form");
    var job = processInput(input);
    if (form) {
      var list = pendingByForm.get(form) || [];
      list.push(job);
      pendingByForm.set(form, list);
      job.finally(function () {
        var cur = pendingByForm.get(form) || [];
        pendingByForm.set(form, cur.filter(function (p) { return p !== job; }));
      });
    }
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    var list = pendingByForm.get(form);
    if (!list || !list.length) return;
    e.preventDefault();
    Promise.all(list).finally(function () {
      pendingByForm.delete(form);
      form.submit();
    });
  }, true);
})();
