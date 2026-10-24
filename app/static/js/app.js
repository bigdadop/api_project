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
      if (alert) { alert.remove(); }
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

  // Reveal controls that only make sense with JavaScript.
  document.querySelectorAll("[data-js-only]").forEach(function (element) {
    element.classList.remove("hidden");
  });
})();
