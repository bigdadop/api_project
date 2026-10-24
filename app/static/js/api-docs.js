/* Initializes the locally vendored Swagger UI. No external requests:
   the spec is served by this app and the online validator is disabled. */
window.addEventListener("load", function () {
  "use strict";
  var target = document.getElementById("swagger-ui");
  var fallback = document.getElementById("docs-fallback");
  if (typeof window.SwaggerUIBundle !== "function") {
    if (fallback) { fallback.classList.remove("hidden"); }
    return;
  }
  window.SwaggerUIBundle({
    url: target.getAttribute("data-spec-url"),
    dom_id: "#swagger-ui",
    deepLinking: true,
    docExpansion: "list",
    defaultModelsExpandDepth: 0,
    displayRequestDuration: true,
    validatorUrl: null
  });
});
