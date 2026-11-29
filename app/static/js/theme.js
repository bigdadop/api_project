/* API Testing Framework - runs in <head> before the page is drawn.
   Applies the viewer's saved choices (theme, collapsed sidebar) so the page never
   flashes the wrong colours or layout, and marks the page as having JavaScript.
   Loaded as a file (not inline) because the Content-Security-Policy forbids inline
   scripts. Browser storage can be missing (private windows, blocked storage); every
   access is guarded, and the page then simply follows the operating system. */
(function () {
  "use strict";
  var root = document.documentElement;
  root.classList.add("js");

  var theme = null;
  var sidebar = null;
  try {
    theme = window.localStorage.getItem("apitf.theme");
    sidebar = window.localStorage.getItem("apitf.sidebar");
  } catch (error) { /* storage unavailable: use the defaults */ }

  if (theme === "light" || theme === "dark") {
    root.setAttribute("data-theme", theme);
  } else {
    theme = "system";
  }
  root.setAttribute("data-theme-choice", theme);
  if (sidebar === "collapsed") { root.classList.add("sidebar-collapsed"); }
})();
