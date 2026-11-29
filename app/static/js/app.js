/* API Testing Framework - progressive enhancements for the dashboard.
   Every page works without this file; it adds confirmations, loading states,
   live JSON validation, suite ordering and small conveniences. */
(function () {
  "use strict";

  // -- Confirmation and loading state on form submit ------------------------
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var question = form.getAttribute("data-confirm");
    if (question && !window.confirm(question)) {
      event.preventDefault();
      return;
    }
    if (form.hasAttribute("data-loading")) {
      var label = form.getAttribute("data-loading") || "Working…";
      var buttons = form.querySelectorAll("button[type=submit], button:not([type])");
      buttons.forEach(function (button) {
        button.classList.add("is-loading");
        button.setAttribute("aria-busy", "true");
        var text = button.querySelector(".btn-text");
        if (text) {
          text.setAttribute("data-original", text.textContent);
          text.textContent = label;
        }
      });
      // Disable after the form data has been collected, to prevent double submits.
      window.setTimeout(function () {
        buttons.forEach(function (button) { button.disabled = true; });
      }, 0);
      var status = document.getElementById("run-status");
      if (status) { status.textContent = label; }
    }
  });

  // Restore buttons when the page is shown again from the back/forward cache.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) { return; }
    document.querySelectorAll(".is-loading").forEach(function (button) {
      button.classList.remove("is-loading");
      button.disabled = false;
      button.removeAttribute("aria-busy");
      var text = button.querySelector(".btn-text");
      if (text && text.getAttribute("data-original")) { text.textContent = text.getAttribute("data-original"); }
    });
  });

  // -- Live JSON validation: <textarea data-json="object|schema|any"> -------
  function validateJson(textarea) {
    var status = document.getElementById(textarea.id + "-status");
    var kind = textarea.getAttribute("data-json");
    if (!status || !kind) { return; }
    var text = textarea.value.trim();
    if (!text) {
      status.textContent = "";
      status.className = "json-status";
      return;
    }
    try {
      var value = JSON.parse(text);
      var isObject = value !== null && typeof value === "object" && !Array.isArray(value);
      if (kind === "object" && !isObject) { throw new Error("must be a JSON object"); }
      if (kind === "schema" && !isObject && typeof value !== "boolean") { throw new Error("must be a JSON object"); }
      status.textContent = "✓ Valid JSON";
      status.className = "json-status ok";
    } catch (error) {
      status.textContent = "Invalid JSON: " + error.message;
      status.className = "json-status bad";
    }
  }

  // Delegated, so fields that only become JSON later (the request body) are covered too.
  var jsonTimer = null;
  document.addEventListener("input", function (event) {
    var textarea = event.target;
    if (!textarea.matches || !textarea.matches("textarea[data-json]")) { return; }
    window.clearTimeout(jsonTimer);
    jsonTimer = window.setTimeout(function () { validateJson(textarea); }, 250);
  });
  document.querySelectorAll("textarea[data-json]").forEach(function (textarea) { validateJson(textarea); });

  // -- Request body mode (none / JSON / raw text) ----------------------------
  function syncBodyMode() {
    var checked = document.querySelector("input[name=body_mode]:checked");
    var field = document.getElementById("body-field");
    var textarea = document.getElementById("body");
    if (!checked || !field || !textarea) { return; }
    field.classList.toggle("hidden", checked.value === "none");
    if (checked.value === "json") {
      textarea.setAttribute("data-json", "any");
    } else {
      textarea.removeAttribute("data-json");
    }
    validateJson(textarea);
    var status = document.getElementById("body-status");
    if (status && checked.value !== "json") { status.textContent = ""; status.className = "json-status"; }
  }
  document.querySelectorAll("input[name=body_mode]").forEach(function (radio) {
    radio.addEventListener("change", syncBodyMode);
  });
  syncBodyMode();

  // -- Suite editor: selection highlight, count and filtering ---------------
  function updateSelection() {
    var rows = document.querySelectorAll("#case-picker tr");
    var count = 0;
    rows.forEach(function (row) {
      var box = row.querySelector("input[type=checkbox]");
      var selected = box && box.checked;
      row.classList.toggle("selected", !!selected);
      if (selected) { count += 1; }
    });
    var counter = document.getElementById("selected-count");
    if (counter) { counter.textContent = count + " selected"; }
  }
  document.querySelectorAll("#case-picker input[type=checkbox]").forEach(function (box) {
    box.addEventListener("change", updateSelection);
  });
  updateSelection();

  var filter = document.getElementById("case-filter");
  if (filter) {
    filter.addEventListener("input", function () {
      var needle = filter.value.trim().toLowerCase();
      document.querySelectorAll("#case-picker tr").forEach(function (row) {
        var haystack = (row.getAttribute("data-search") || "").toLowerCase();
        row.classList.toggle("hidden", needle !== "" && haystack.indexOf(needle) === -1);
      });
    });
  }

  // -- Click actions: format JSON, reorder rows, dismiss alerts, copy text --
  document.addEventListener("click", function (event) {
    var format = event.target.closest("[data-format]");
    if (format) {
      var target = document.getElementById(format.getAttribute("data-format"));
      if (target && target.value.trim()) {
        try { target.value = JSON.stringify(JSON.parse(target.value), null, 2); } catch (error) { /* status shows the error */ }
        validateJson(target);
      }
      return;
    }
    var move = event.target.closest("[data-move]");
    if (move) {
      var row = move.closest("tr");
      if (move.getAttribute("data-move") === "up" && row.previousElementSibling) {
        row.parentNode.insertBefore(row, row.previousElementSibling);
      } else if (move.getAttribute("data-move") === "down" && row.nextElementSibling) {
        row.parentNode.insertBefore(row.nextElementSibling, row);
      }
      move.focus();
      return;
    }
    var dismiss = event.target.closest("[data-dismiss]");
    if (dismiss) {
      var alert = dismiss.closest(".alert");
      if (alert) { dismissAlert(alert); }
      return;
    }
    var copy = event.target.closest("[data-copy]");
    if (copy && navigator.clipboard) {
      var source = document.getElementById(copy.getAttribute("data-copy"));
      if (source) {
        navigator.clipboard.writeText(source.textContent.trim()).then(function () {
          var original = copy.textContent;
          copy.textContent = "Copied";
          window.setTimeout(function () { copy.textContent = original; }, 1500);
        });
      }
    }
  });

  // -- Filters that apply as soon as a select changes ------------------------
  document.querySelectorAll("select[data-autosubmit]").forEach(function (select) {
    select.addEventListener("change", function () { select.form.submit(); });
  });

  var root = document.documentElement;

  // Browser storage can be unavailable (private windows, blocked site data).
  function remember(key, value) {
    try {
      if (value === null) { window.localStorage.removeItem(key); } else { window.localStorage.setItem(key, value); }
    } catch (error) { /* the choice then lasts for this page only */ }
  }

  // -- Toast messages: success and info hide by themselves -------------------
  function dismissAlert(alert) {
    if (alert.classList.contains("is-leaving")) { return; }
    alert.classList.add("is-leaving");
    window.setTimeout(function () { alert.remove(); }, 220);
  }
  document.querySelectorAll(".flash-list .alert-success, .flash-list .alert-info").forEach(function (alert) {
    var timer = null;
    function start() { timer = window.setTimeout(function () { dismissAlert(alert); }, 6000); }
    function stop() { window.clearTimeout(timer); }
    alert.addEventListener("mouseenter", stop);
    alert.addEventListener("mouseleave", start);
    alert.addEventListener("focusin", stop);
    alert.addEventListener("focusout", start);
    start();
  });

  // -- Colour theme: follow system -> light -> dark ---------------------------
  var THEMES = ["system", "light", "dark"];
  var THEME_NAMES = { system: "follow system", light: "light", dark: "dark" };
  var themeButton = document.querySelector("[data-theme-toggle]");
  function applyTheme(choice) {
    if (choice === "system") { root.removeAttribute("data-theme"); } else { root.setAttribute("data-theme", choice); }
    root.setAttribute("data-theme-choice", choice);
    if (themeButton) {
      var next = THEMES[(THEMES.indexOf(choice) + 1) % THEMES.length];
      themeButton.setAttribute("aria-label", "Colour theme: " + THEME_NAMES[choice] + ". Switch to " + THEME_NAMES[next]);
      themeButton.title = "Theme: " + THEME_NAMES[choice];
    }
  }
  if (themeButton) {
    applyTheme(root.getAttribute("data-theme-choice") || "system");
    themeButton.addEventListener("click", function () {
      var current = root.getAttribute("data-theme-choice") || "system";
      var next = THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
      applyTheme(next);
      remember("apitf.theme", next === "system" ? null : next);
    });
  }

  // -- Desktop: collapse the sidebar to icons --------------------------------
  var sidebarButton = document.querySelector("[data-sidebar-toggle]");
  function syncSidebarButton() {
    var collapsed = root.classList.contains("sidebar-collapsed");
    sidebarButton.setAttribute("aria-expanded", String(!collapsed));
    sidebarButton.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    sidebarButton.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
  }
  if (sidebarButton) {
    syncSidebarButton();
    sidebarButton.addEventListener("click", function () {
      var collapsed = root.classList.toggle("sidebar-collapsed");
      remember("apitf.sidebar", collapsed ? "collapsed" : null);
      syncSidebarButton();
    });
  }

  // -- Phones: the sidebar opens as a drawer ----------------------------------
  var drawerButton = document.querySelector("[data-drawer-toggle]");
  var sidebar = document.getElementById("sidebar");
  var backdrop = document.querySelector(".drawer-backdrop");
  var mainArea = document.querySelector(".main");
  function setDrawer(open, returnFocus) {
    root.classList.toggle("drawer-open", open);
    drawerButton.setAttribute("aria-expanded", String(open));
    drawerButton.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    if (backdrop) { backdrop.hidden = !open; }
    // While the drawer is open, the page behind it cannot be reached with Tab.
    if (mainArea) { mainArea.inert = open; }
    if (open) {
      var target = sidebar.querySelector(".nav a[aria-current]") || sidebar.querySelector("a");
      if (target) { target.focus(); }
    } else if (returnFocus) {
      drawerButton.focus();
    }
  }
  if (drawerButton && sidebar) {
    drawerButton.addEventListener("click", function () { setDrawer(!root.classList.contains("drawer-open"), true); });
    if (backdrop) { backdrop.addEventListener("click", function () { setDrawer(false, true); }); }
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && root.classList.contains("drawer-open")) { setDrawer(false, true); }
    });
    // Leaving phone width (rotating a tablet, resizing a window) closes the drawer.
    var wide = window.matchMedia("(min-width: 901px)");
    var onResize = function () { if (wide.matches && root.classList.contains("drawer-open")) { setDrawer(false, false); } };
    if (wide.addEventListener) { wide.addEventListener("change", onResize); }
  }

  // -- Quick test: URL box, keyboard shortcuts, cURL hint, auth fields ---------
  function submitRun(form) {
    var button = form.querySelector("[data-run-button]");
    if (form.requestSubmit) { form.requestSubmit(button || undefined); } else if (button) { button.click(); }
  }
  function looksLikeCurl(text) { return /^\s*curl(\.exe)?\s/i.test(text); }
  document.querySelectorAll("[data-request-url]").forEach(function (box) {
    var form = box.form;
    var hint = form ? form.querySelector("[data-curl-hint]") : null;
    function fit() {
      box.style.height = "auto";  // CSSOM, allowed by the CSP (unlike style="" attributes)
      var height = Math.min(box.scrollHeight + 2, 256);
      box.style.height = Math.max(height, 42) + "px";
      box.classList.toggle("is-multiline", box.scrollHeight > 260);
    }
    function updateHint() {
      if (!hint) { return; }
      hint.textContent = looksLikeCurl(box.value)
        ? "cURL command detected: press Run to import it. Nothing is sent until you review it and press Run again."
        : hint.getAttribute("data-default");
    }
    box.addEventListener("input", function () { fit(); updateHint(); });
    box.addEventListener("keydown", function (event) {
      // Enter runs (like a normal one-line field); Shift+Enter adds a line for long cURL commands.
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (form && box.value.trim()) { submitRun(form); }
      }
    });
    fit();
    updateHint();
  });
  var quickForm = document.getElementById("quick-test-form");
  if (quickForm) {
    quickForm.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        submitRun(quickForm);
      }
    });
  }
  var authSelect = document.querySelector("[data-auth-type]");
  function syncAuth() {
    document.querySelectorAll("[data-auth-for]").forEach(function (group) {
      group.classList.toggle("is-shown", group.getAttribute("data-auth-for") === authSelect.value);
    });
  }
  if (authSelect) {
    authSelect.addEventListener("change", syncAuth);
    syncAuth();
  }

  // -- Count-up for headline numbers: <span data-count="92.5" data-decimals="1"> --
  // The final number is already in the page; this only animates towards it.
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduceMotion && window.requestAnimationFrame) {
    document.querySelectorAll("[data-count]").forEach(function (element) {
      var target = parseFloat(element.getAttribute("data-count"));
      var decimals = parseInt(element.getAttribute("data-decimals") || "0", 10);
      if (isNaN(target) || target === 0) { return; }
      var started = null;
      var duration = 600;
      function step(now) {
        if (started === null) { started = now; }
        var progress = Math.min((now - started) / duration, 1);
        var eased = 1 - Math.pow(1 - progress, 3);
        element.textContent = (target * eased).toFixed(decimals);
        if (progress < 1) { window.requestAnimationFrame(step); } else { element.textContent = target.toFixed(decimals); }
      }
      window.requestAnimationFrame(step);
    });
  }

  // -- AI: explain a failed result without leaving the page --------------------
  // The answer is inserted with textContent only: model output is never parsed as HTML.
  function aiAnswer(data) {
    var box = document.createElement("div");
    box.className = "ai-answer";
    box.setAttribute("role", "note");
    var head = document.createElement("div");
    head.className = "ai-answer-head";
    head.textContent = "✦ AI explanation ";
    var meta = document.createElement("span");
    meta.className = "muted small";
    meta.textContent = data.model + (data.seconds ? " · " + data.seconds + " s" : "") + " · a suggestion; check it against the data";
    head.appendChild(meta);
    var list = document.createElement("dl");
    list.className = "kv";
    [["Likely cause", data.cause], ["How to fix", data.fix], ["Check next", data.next_check]].forEach(function (pair) {
      var term = document.createElement("dt");
      term.textContent = pair[0];
      var value = document.createElement("dd");
      value.textContent = pair[1] || "";
      list.appendChild(term);
      list.appendChild(value);
    });
    box.appendChild(head);
    box.appendChild(list);
    return box;
  }
  document.querySelectorAll("form[data-ai-explain]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.fetch) { return; }  // plain form submit as fallback
      event.preventDefault();
      var panel = form.closest("[data-ai-panel]");
      var button = form.querySelector("button");
      var note = form.querySelector("[data-ai-status]");
      button.disabled = true;
      note.className = "ai-thinking";
      note.textContent = "Thinking… the first answer after a pause can take a few seconds";
      window.fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "Accept": "application/json" },
        credentials: "same-origin"
      }).then(function (response) {
        return response.json().then(function (data) { return { ok: response.ok, data: data }; });
      }).then(function (reply) {
        if (!reply.ok) { throw new Error(reply.data.error ? reply.data.error.message : "The AI assistant could not answer"); }
        panel.replaceChildren(aiAnswer(reply.data));
      }).catch(function (error) {
        button.disabled = false;
        note.className = "help mt-0 field-error";
        note.textContent = error.message;
      });
    });
  });

  // Reveal controls that only make sense with JavaScript.
  document.querySelectorAll("[data-js-only]").forEach(function (element) {
    element.classList.remove("hidden");
  });
})();
