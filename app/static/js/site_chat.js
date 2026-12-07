/* Chat helper on the public website. Answers come from the website's own content (courses, FAQs, contact details).
   Nothing is stored. Text from the AI is added with textContent, never as HTML. */
(function () {
  "use strict";
  var me = document.currentScript;
  var url = me && me.getAttribute("data-url");
  if (!url) { return; }
  var name = (me.getAttribute("data-name") || "us");
  var history = [];

  var btn = document.createElement("button");
  btn.type = "button"; btn.className = "chat-fab"; btn.setAttribute("aria-label", "Chat with us");
  btn.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';
  var box = document.createElement("section");
  box.className = "chat-box"; box.hidden = true; box.setAttribute("aria-label", "Chat");
  box.innerHTML =
    '<header><strong class="chat-title"></strong><button type="button" class="chat-x" aria-label="Close">&times;</button></header>' +
    '<div class="chat-log" aria-live="polite"></div>' +
    '<div class="chat-chips" style="display:flex;flex-wrap:wrap;gap:.35rem;padding:.4rem .75rem 0;"></div>' +
    '<form class="chat-form"><input maxlength="400" autocomplete="off" placeholder="Type your question…" aria-label="Your question">' +
    '<button type="submit">Send</button></form>' +
    '<div class="chat-note">AI assistant. For admission or callback: <a href="/enquire/" style="color:var(--primary);font-weight:600">Fill enquiry form &rarr;</a></div>';
  box.querySelector(".chat-title").textContent = "Ask " + name;
  document.body.appendChild(btn);
  document.body.appendChild(box);

  var log = box.querySelector(".chat-log");
  var chips = box.querySelector(".chat-chips");
  var form = box.querySelector(".chat-form");
  var input = form.querySelector("input");
  var sendBtn = form.querySelector("button[type=submit]");
  var busy = false;

  function add(role, text) {
    var d = document.createElement("div");
    d.className = "chat-msg " + role;
    d.textContent = text;
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }
  add("bot", "Hello! Ask me about our courses, faculty, results, timings or admission.");

  function ask(q) {
    q = (q || "").trim();
    if (!q || busy) { return; }
    busy = true;
    chips.hidden = true;
    add("me", q);
    var wait = add("bot", "…");
    input.value = ""; input.disabled = true; sendBtn.disabled = true;
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "Accept": "application/json" },
                 body: JSON.stringify({ question: q, history: history.slice(-6) }) })
      .then(function (r) {
        return r.json().catch(function () { return null; }).then(function (j) {
          if (r.status === 429) { throw new Error((j && j.error) || "Too many questions just now. Please try again shortly or call us."); }
          if (!j || !j.ok) { throw new Error((j && j.error) || "Sorry, I could not answer. Please call us or use the enquiry form."); }
          return j;
        });
      })
      .then(function (j) {
        wait.textContent = j.answer;
        history.push({ role: "user", text: q }, { role: "model", text: j.answer });
        if (/enquir|admission|demo|call|visit/i.test(j.answer) && !box.querySelector(".chat-enq-cta")) {
          var cta = document.createElement("a");
          cta.href = "/enquire/";
          cta.className = "chat-enq-cta";
          cta.textContent = "Open Admission Enquiry Form ->";
          cta.style.cssText = "align-self:flex-start;font-size:.82rem;font-weight:600;padding:.3rem .65rem;border-radius:8px;background:var(--primary);color:#fff;text-decoration:none;";
          log.appendChild(cta);
        }
      })
      .catch(function (e) { wait.textContent = (e && e.message) || "Sorry, something went wrong."; wait.classList.add("err"); })
      .then(function () { busy = false; input.disabled = false; sendBtn.disabled = false; input.focus(); log.scrollTop = log.scrollHeight; });
  }

  ["Which courses do you offer?", "Who are your faculty?", "How do I take admission?"].forEach(function (q) {
    var b = document.createElement("button");
    b.type = "button"; b.textContent = q;
    b.style.cssText = "font-size:.78rem;padding:.2rem .55rem;border-radius:999px;border:1px solid var(--line);background:#fff;cursor:pointer;";
    b.addEventListener("click", function () { ask(q); });
    chips.appendChild(b);
  });

  btn.addEventListener("click", function () { box.hidden = !box.hidden; if (!box.hidden) { input.focus(); } });
  box.querySelector(".chat-x").addEventListener("click", function () { box.hidden = true; btn.focus(); });
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    ask(input.value);
  });
})();
