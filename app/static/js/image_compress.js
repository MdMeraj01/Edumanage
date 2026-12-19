/* Fast client-side WebP converter + bounded batch compressor (safe for up to 30 gallery photos at once). */
(function () {
  var ALLOWED_EXT = /\.(jpe?g|png|webp)$/i;
  var IS_WEBP = /\.webp$/i;
  var pendingByForm = new WeakMap();
  var webpSupportPromise = null;

  function checkWebpSupport() {
    if (webpSupportPromise) return webpSupportPromise;
    webpSupportPromise = new Promise(function (resolve) {
      try {
        var c = document.createElement("canvas");
        c.width = 2;
        c.height = 2;
        if (c.toDataURL("image/webp").indexOf("data:image/webp") === 0 && c.toBlob) {
          c.toBlob(function (b) { resolve(!!(b && b.type === "image/webp")); }, "image/webp", 0.8);
          return;
        }
      } catch (e) {}
      resolve(false);
    });
    return webpSupportPromise;
  }

  function isImageInput(input) {
    if (!input || input.type !== "file" || input.dataset.noCompress === "1") return false;
    var acc = (input.getAttribute("accept") || "").toLowerCase();
    return acc.indexOf("image/") !== -1 || acc.indexOf(".jpg") !== -1 || acc.indexOf(".png") !== -1 || acc.indexOf(".webp") !== -1;
  }

  function formatSize(bytes) {
    if (bytes >= 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + " MB";
    return Math.max(1, Math.round(bytes / 1024)) + " KB";
  }

  function targetConfig(input, count) {
    var form = input.closest("form");
    var isSite = (location.pathname.indexOf("/cms") !== -1) || (form && (form.action || "").indexOf("/cms") !== -1);
    var baseMaxPx = parseInt(input.dataset.maxPx || (isSite ? "1500" : "900"), 10);
    var baseTargetKb = parseInt(input.dataset.targetKb || (isSite ? "220" : "150"), 10);
    var minTriggerBytes = parseInt(input.dataset.minBytes || String(120 * 1024), 10);
    var maxPx = count > 4 ? Math.min(baseMaxPx, 1280) : baseMaxPx;
    var targetBytes = baseTargetKb * 1024;
    if (count > 4) {
      var perFileCap = Math.floor((10 * 1024 * 1024) / count);
      targetBytes = Math.max(85 * 1024, Math.min(targetBytes, perFileCap));
    }
    return { maxPx: maxPx, targetBytes: targetBytes, minTriggerBytes: minTriggerBytes };
  }

  function statusNode(input) {
    var cur = input.nextElementSibling;
    while (cur && cur.classList && cur.classList.contains("invalid-feedback")) {
      cur = cur.nextElementSibling;
    }
    if (cur && cur.dataset && cur.dataset.compressNote === "1") return cur;
    var parent = input.parentElement;
    if (parent) {
      var existing = parent.parentElement && parent.parentElement.querySelector('[data-compress-note="1"]');
      if (existing) return existing;
    }
    var el = document.createElement("div");
    el.className = "form-text text-success w-100";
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

  async function compressOne(file, cfg, useWebp) {
    if (!file || (!file.type && !ALLOWED_EXT.test(file.name || ""))) return file;
    if (file.type && file.type.indexOf("image/") !== 0 && !ALLOWED_EXT.test(file.name || "")) return file;

    var alreadyWebp = file.type === "image/webp" || IS_WEBP.test(file.name || "");
    if (alreadyWebp && file.size <= cfg.minTriggerBytes) return file;

    var bmp = null;
    var canvas = null;
    try {
      bmp = await decodeImage(file);
      var sw = bmp.width || bmp.naturalWidth;
      var sh = bmp.height || bmp.naturalHeight;
      if (!sw || !sh) return file;

      var scale = Math.min(1, cfg.maxPx / Math.max(sw, sh));
      var tw = Math.max(1, Math.round(sw * scale));
      var th = Math.max(1, Math.round(sh * scale));

      canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      var ctx = canvas.getContext("2d");
      if (!ctx) return file;
      ctx.drawImage(bmp, 0, 0, tw, th);

      var bestBlob = null;
      var outExt = ".webp";
      var outType = "image/webp";

      if (useWebp) {
        var wQuals = [0.80, 0.65];
        for (var i = 0; i < wQuals.length; i++) {
          var wb = await canvasToBlob(canvas, "image/webp", wQuals[i]);
          if (!wb) continue;
          bestBlob = wb;
          if (wb.size <= cfg.targetBytes) break;
        }
        if (alreadyWebp && bestBlob && bestBlob.size >= file.size) return file;
      } else {
        var keepAlpha = file.type === "image/png" && canvasHasTransparency(ctx, tw, th);
        if (keepAlpha) {
          bestBlob = await canvasToBlob(canvas, "image/png");
          outExt = ".png";
          outType = "image/png";
        } else {
          var jQuals = [0.82, 0.68];
          for (var j = 0; j < jQuals.length; j++) {
            var jb = await canvasToBlob(canvas, "image/jpeg", jQuals[j]);
            if (!jb) continue;
            bestBlob = jb;
            if (jb.size <= cfg.targetBytes) break;
          }
          outExt = ".jpg";
          outType = "image/jpeg";
        }
        if (bestBlob && bestBlob.size >= file.size) return file;
      }

      if (!bestBlob) return file;
      var baseName = (file.name || "photo").replace(/\.[^.]+$/, "") || "photo";
      return new File([bestBlob], baseName + outExt, { type: outType, lastModified: Date.now() });
    } catch (e) {
      return file;
    } finally {
      if (bmp && typeof bmp.close === "function") {
        try { bmp.close(); } catch (e) {}
      }
      if (canvas) {
        canvas.width = 0;
        canvas.height = 0;
      }
    }
  }

  async function processInput(input) {
    if (!input.files || !input.files.length || typeof DataTransfer === "undefined") return;
    var originals = Array.prototype.slice.call(input.files);
    var note = statusNode(input);
    var maxFiles = parseInt(input.dataset.maxFiles || "0", 10);
    if (maxFiles > 0 && originals.length > maxFiles) {
      input.dataset.overLimit = "1";
      note.className = "form-text text-danger w-100";
      note.textContent = "Too many pictures selected (" + originals.length + "). Choose at most " + maxFiles + " at a time.";
      return;
    }
    delete input.dataset.overLimit;

    note.className = "form-text text-success w-100";
    var cfg = targetConfig(input, originals.length);
    var useWebp = await checkWebpSupport();
    var origTotal = originals.reduce(function (s, f) { return s + (f.size || 0); }, 0);
    var total = originals.length;
    var done = 0;
    note.textContent = total > 1
      ? "Converting 0/" + total + " to WebP (" + formatSize(origTotal) + ")..."
      : "Converting to WebP (" + formatSize(origTotal) + ")...";

    var outFiles = new Array(total);
    var nextIdx = 0;
    var workers = Math.min(3, total);

    async function worker() {
      while (nextIdx < total) {
        var idx = nextIdx++;
        outFiles[idx] = await compressOne(originals[idx], cfg, useWebp);
        done++;
        if (total > 1) {
          note.textContent = "Converting " + done + "/" + total + " to WebP...";
        }
      }
    }

    var tasks = [];
    for (var w = 0; w < workers; w++) tasks.push(worker());
    await Promise.all(tasks);

    var dt = new DataTransfer();
    for (var k = 0; k < outFiles.length; k++) {
      if (outFiles[k]) dt.items.add(outFiles[k]);
    }
    input.files = dt.files;

    var finalTotal = outFiles.reduce(function (s, f) { return s + (f ? (f.size || 0) : 0); }, 0);
    note.textContent = (total > 1 ? total + " WebP ready: " : "WebP ready: ")
      + formatSize(origTotal) + " \u2192 " + formatSize(finalTotal);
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
    var over = form && form.querySelector('input[type="file"][data-over-limit="1"]');
    if (over) {
      e.preventDefault();
      over.focus();
      return;
    }
    var list = pendingByForm.get(form);
    var btn = form && form.querySelector('button[type="submit"], button:not([type])');
    if (list && list.length) {
      e.preventDefault();
      if (btn) {
        btn.disabled = true;
        btn.dataset.origText = btn.textContent;
        btn.textContent = "Preparing WebP...";
      }
      Promise.all(list).finally(function () {
        pendingByForm.delete(form);
        if (btn) btn.textContent = "Saving...";
        form.submit();
      });
      return;
    }
    if (btn && form.querySelector('input[type="file"][multiple]')) {
      btn.disabled = true;
      btn.textContent = "Uploading...";
    }
  });
})();
