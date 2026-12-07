/* AI helpers for the admin panel.
   - window.EduAI.post(url, data)  -> Promise with the JSON answer (rejects with a message safe to show)
   - window.EduAI.busy(button, on) -> disables a button and shows "Thinking..."
   - the floating "Ask AI" assistant (only when <body data-ai-assistant> is set by the server)
   Text from the AI is always put in with textContent, never as HTML. */
(function () {
  "use strict";

  function token() {
    var m = document.querySelector('meta[name="csrf-token"]');
    if (m) { return m.getAttribute("content"); }
    var i = document.querySelector('input[name="csrf_token"]');
    return i ? i.value : "";
  }

  var _inflight = {};

  function post(url, data) {
    if (_inflight[url]) {
      return Promise.reject(new Error("Already working on this request. Please wait a moment."));
    }
    _inflight[url] = true;
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": token() },
      body: JSON.stringify(data || {})
    }).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (j) {
        if (r.status === 429) { throw new Error((j && j.error) || "Many people are using AI right now or your hourly limit is reached. Please wait a minute and try again."); }
        if (!j) { throw new Error("Something went wrong. Please refresh the page and try again."); }
        if (!j.ok) { throw new Error(j.error || "Something went wrong. Please try again."); }
        return j;
      });
    }, function () { throw new Error("Could not reach the server. Check the internet connection."); })
      .then(function (res) { delete _inflight[url]; return res; },
            function (err) { delete _inflight[url]; throw err; });
  }

  function busy(btn, on) {
    if (!btn) { return; }
    if (on) {
      btn.dataset.label = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>Thinking…';
    } else {
      btn.disabled = false;
      if (btn.dataset.label) { btn.innerHTML = btn.dataset.label; }
    }
  }

  /* Show a short message (error or info) in a container, as plain text. */
  function say(box, text, kind) {
    if (!box) { return; }
    box.innerHTML = "";
    if (!text) { return; }
    var d = document.createElement("div");
    d.className = "alert alert-" + (kind || "danger") + " py-2 mb-2";
    d.setAttribute("role", "alert");
    d.textContent = text;
    box.appendChild(d);
  }

  /* Put text into a form field and tell the page (so counters / editors notice). */
  function fill(el, text) {
    if (!el) { return; }
    el.value = text;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.focus();
  }

  window.EduAI = { post: post, busy: busy, say: say, fill: fill };

  /* ------------------------------------------------------------ floating "Ask AI" assistant */
  if (!document.body.hasAttribute("data-ai-assistant")) { return; }
  var url = document.body.getAttribute("data-ai-assistant");
  var history = [];

  var fab = document.createElement("button");
  fab.type = "button"; fab.className = "ai-fab"; fab.setAttribute("aria-label", "Ask AI about your institute");
  fab.innerHTML = '<i class="bi bi-stars" aria-hidden="true"></i><span class="d-none d-sm-inline">Ask AI</span>';

  var panel = document.createElement("section");
  panel.className = "ai-panel"; panel.hidden = true; panel.setAttribute("aria-label", "AI assistant");
  panel.innerHTML =
    '<header><strong><i class="bi bi-stars"></i> Ask AI</strong>' +
    '<button type="button" class="ai-x" aria-label="Close">&times;</button></header>' +
    '<div class="ai-log" aria-live="polite"></div>' +
    '<div class="ai-chips"></div>' +
    '<form class="ai-form"><input class="form-control" maxlength="500" autocomplete="off" ' +
    'placeholder="Ask about fees, students, enquiries… (any language)" aria-label="Your question">' +
    '<button class="btn btn-em" type="submit" aria-label="Send"><i class="bi bi-send"></i></button></form>' +
    '<div class="ai-note">Answers come from your institute\u2019s current numbers. Please check important figures in the app.</div>';
  document.body.appendChild(fab);
  document.body.appendChild(panel);

  var log = panel.querySelector(".ai-log");
  var form = panel.querySelector(".ai-form");
  var input = form.querySelector("input");
  var chips = panel.querySelector(".ai-chips");

  function add(role, text) {
    var d = document.createElement("div");
    d.className = "ai-msg " + role;
    d.textContent = text;
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }

  function ask(q) {
    q = (q || "").trim();
    if (!q || input.disabled) { return; }
    chips.hidden = true;
    add("me", q);
    var wait = add("bot", "Thinking…");
    input.value = ""; input.disabled = true;
    post(url, { question: q, history: history.slice(-6) }).then(function (r) {
      wait.textContent = r.answer;
      history.push({ role: "user", text: q }, { role: "model", text: r.answer });
    }).catch(function (e) {
      wait.textContent = e.message; wait.classList.add("err");
    }).then(function () { input.disabled = false; input.focus(); log.scrollTop = log.scrollHeight; });
  }

  ["How is attendance today?", "How much fee is overdue?", "Which enquiries need follow-up?", "How is this month going?"].forEach(function (q) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn btn-sm btn-outline-secondary"; b.textContent = q;
    b.addEventListener("click", function () { ask(q); });
    chips.appendChild(b);
  });
  add("bot", "Hello! Ask me about your students, fees, enquiries or this month\u2019s money. I only read data; I cannot change anything.");

  fab.addEventListener("click", function () { panel.hidden = !panel.hidden; if (!panel.hidden) { input.focus(); } });
  panel.querySelector(".ai-x").addEventListener("click", function () { panel.hidden = true; fab.focus(); });
  form.addEventListener("submit", function (e) { e.preventDefault(); ask(input.value); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) { panel.hidden = true; fab.focus(); } });
})();
