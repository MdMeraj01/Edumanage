/* A small rich-text editor for the website editor. The server cleans whatever is saved, so this only has to be convenient. */
(function () {
  "use strict";
  document.querySelectorAll(".rt").forEach(function (box) {
    var area = box.querySelector(".rt-area");
    var field = box.querySelector("textarea");
    var form = box.closest("form");
    if (!area || !field) { return; }

    function run(cmd, arg) {
      area.focus();
      if (cmd === "link") {
        var url = window.prompt("Link address (https://...)", "https://");
        if (!url) { return; }
        if (!/^(https?:\/\/|mailto:|tel:|\/)/i.test(url.trim())) { window.alert("The link must start with https://"); return; }
        document.execCommand("createLink", false, url.trim());
      } else {
        document.execCommand(cmd, false, arg || null);
      }
    }
    box.querySelectorAll("[data-cmd]").forEach(function (btn) {
      btn.addEventListener("mousedown", function (e) { e.preventDefault(); run(btn.getAttribute("data-cmd"), btn.getAttribute("data-arg")); });
    });
    area.addEventListener("paste", function (e) {            // paste as plain text: no styles from other web pages
      e.preventDefault();
      var text = (e.clipboardData || window.clipboardData).getData("text/plain");
      document.execCommand("insertText", false, text);
    });
    if (form) { form.addEventListener("submit", function () { field.value = area.innerHTML; }); }
  });
})();
