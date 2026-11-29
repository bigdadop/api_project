/* API Testing Framework - dashboard charts (Chart.js 4, served locally).
   Each <canvas data-chart='{...}'> carries its data as JSON written by the server
   (see chart_specs in app/routes/dashboard/overview.py). Colours are roles
   ("pass", "series-1"...) resolved from CSS custom properties, so the charts follow
   the light / dark theme and are redrawn when it changes. Every chart also has a
   text summary (aria-label) and a "View as table" section in the page. */
(function () {
  "use strict";
  if (!window.Chart) { return; }

  var root = document.documentElement;
  var ROLE_COLOURS = {
    "series-1": "--series-1",
    "series-2": "--series-2",
    pass: "--chart-pass",
    fail: "--chart-fail",
    error: "--chart-error"
  };
  var charts = [];

  function css(name) { return getComputedStyle(root).getPropertyValue(name).trim(); }

  function formatter(unit) {
    return function (value) {
      if (value === null || value === undefined || isNaN(value)) { return "–"; }
      if (unit === "%") { return Number(value).toFixed(value % 1 ? 1 : 0) + "%"; }
      if (unit === "ms") { return value >= 1000 ? (value / 1000).toFixed(2) + " s" : Math.round(value) + " ms"; }
      return value + (unit ? " " + unit : "");
    };
  }

  function shorten(text, max) { return text.length > max ? text.slice(0, max - 1) + "…" : text; }

  function build(canvas) {
    var spec;
    try { spec = JSON.parse(canvas.getAttribute("data-chart")); } catch (error) { return; }
    var muted = css("--text-muted");
    var grid = css("--border");
    var surface = css("--surface");
    var fmt = formatter(spec.unit);
    var horizontal = spec.type === "hbar";
    var stacked = spec.type === "stacked";
    var line = spec.type === "line";
    var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var fewPoints = (spec.labels || []).length <= 30;

    var datasets = spec.series.map(function (series) {
      var colour = css(ROLE_COLOURS[series.color] || "--series-1");
      var dataset = { label: series.label, data: series.values, borderColor: colour, backgroundColor: colour };
      if (line) {
        dataset.borderWidth = 2;
        dataset.tension = 0;  // straight segments: a curve would suggest values between runs that never existed
        dataset.spanGaps = true;
        dataset.pointRadius = fewPoints ? 3 : 0;
        dataset.pointHoverRadius = 6;
        dataset.pointBackgroundColor = colour;
        dataset.pointBorderColor = surface;
        dataset.pointBorderWidth = 1.5;
      } else {
        // Thin bars with rounded data ends; a surface-coloured edge separates stacked segments.
        dataset.borderColor = surface;
        dataset.borderWidth = stacked ? 1 : 0;
        dataset.borderRadius = 4;
        dataset.borderSkipped = stacked ? false : "start";
        dataset.maxBarThickness = horizontal ? 22 : 28;
      }
      return dataset;
    });

    var valueAxis = {
      stacked: stacked,
      beginAtZero: true,
      grid: { color: grid, drawTicks: false },
      border: { display: false },
      ticks: { color: muted, padding: 6, maxTicksLimit: 5, callback: function (value) { return fmt(value); } }
    };
    if (spec.min !== undefined) { valueAxis.min = spec.min; }
    if (spec.max !== undefined) { valueAxis.max = spec.max; }
    var categoryAxis = {
      stacked: stacked,
      grid: { display: false },
      border: { color: grid },
      ticks: {
        color: muted,
        autoSkip: true,
        maxRotation: 0,
        maxTicksLimit: horizontal ? undefined : 10,
        callback: function (value) { return shorten(String(this.getLabelForValue(value)), horizontal ? 38 : 12); }
      }
    };

    charts.push(new window.Chart(canvas, {
      type: line ? "line" : "bar",
      data: { labels: spec.labels, datasets: datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: reduceMotion ? false : { duration: 500 },
        indexAxis: horizontal ? "y" : "x",
        interaction: { mode: horizontal ? "nearest" : "index", intersect: false, axis: horizontal ? "y" : "x" },
        plugins: {
          legend: { display: false },  // the legend is HTML next to the title (with text marks)
          tooltip: {
            callbacks: {
              title: function (items) {
                var index = items[0].dataIndex;
                return spec.titles ? spec.titles[index] : items[0].label;
              },
              label: function (item) {
                return " " + item.dataset.label + ": " + fmt(horizontal ? item.parsed.x : item.parsed.y);
              }
            }
          }
        },
        scales: horizontal ? { x: valueAxis, y: categoryAxis } : { x: categoryAxis, y: valueAxis }
      }
    }));
  }

  function renderAll() {
    charts.forEach(function (chart) { chart.destroy(); });
    charts = [];
    window.Chart.defaults.font.family = css("--font") || window.Chart.defaults.font.family;
    window.Chart.defaults.color = css("--text-muted");
    document.querySelectorAll("canvas[data-chart]").forEach(build);
  }

  renderAll();
  // Redraw with the new colours when the theme switch or the OS setting changes.
  new MutationObserver(renderAll).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
  var scheme = window.matchMedia("(prefers-color-scheme: dark)");
  if (scheme.addEventListener) { scheme.addEventListener("change", renderAll); }
})();
