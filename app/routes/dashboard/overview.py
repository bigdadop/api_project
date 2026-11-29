"""Overview page (dashboard with trends) and the API documentation page."""

from __future__ import annotations

from typing import Any

from flask import current_app, make_response, render_template, request

from ...config import mock_api_base_url
from ...services import history, insights
from ...services import test_management as service
from ...services.secret_store import secret_status
from ...services.site_permissions import build_policy
from ...web_security import API_DOCS_CSP
from . import dashboard_bp

DEFAULT_WINDOW = 30


@dashboard_bp.get("/")
def overview():
    config = current_app.config
    environments = service.list_environments()
    missing_secrets = sorted(
        {
            f"{env.name}: {name}"
            for env in environments
            for name, ok in secret_status(env.secret_refs or {}).items()
            if not ok
        }
    )
    suites = service.list_suites()
    size = request.args.get("window", DEFAULT_WINDOW, type=int)
    size = size if size in insights.WINDOWS else DEFAULT_WINDOW
    suite_id = request.args.get("suite", type=int)
    selected_suite = next((suite for suite in suites if suite.id == suite_id), None)

    window = insights.load_window(size, selected_suite.id if selected_suite else None)
    points = insights.run_points(window.runs)
    slowest = insights.slowest_endpoints(window)
    return render_template(
        "overview.html",
        stats=history.dashboard_stats(),
        recent_runs=history.query_runs(limit=8).items,
        suites=suites,
        environments=environments,
        policy=build_policy(config).describe(),
        limits={
            "max_response_bytes": config["MAX_RESPONSE_BYTES"],
            "max_redirects": config["MAX_REDIRECTS"],
            "max_timeout_seconds": config["MAX_TIMEOUT_SECONDS"],
        },
        mock_url=mock_api_base_url(config) if config["MOCK_API_ENABLED"] else None,
        missing_secrets=missing_secrets,
        window_size=size,
        windows=insights.WINDOWS,
        selected_suite=selected_suite,
        kpis=insights.kpis(window),
        points=points,
        slowest=slowest,
        flaky=insights.flaky_tests(),
        charts=chart_specs(points, slowest),
    )


def chart_specs(points: list[dict[str, Any]], slowest: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Data for static/js/charts.js, one entry per chart; the template renders it as JSON.

    Colours are named by role ("pass", "series-1"...) and resolved from CSS custom
    properties in the browser, so the charts follow the light/dark theme.
    """
    labels = [point["label"] for point in points]
    titles = [f"Run {point['label']} - {point['name']}" for point in points]
    rates = [point["pass_rate"] for point in points]
    avg = [point["avg_ms"] for point in points]
    p95 = [point["p95_ms"] for point in points]
    known_rates = [rate for rate in rates if rate is not None]
    known_avg = [value for value in avg if value is not None]
    return {
        "pass_rate": {
            "type": "line",
            "labels": labels,
            "titles": titles,
            "unit": "%",
            "min": 0,
            "max": 100,
            "series": [{"label": "Pass rate", "color": "series-1", "values": rates}],
            "summary": (
                f"Pass rate over {len(points)} runs, from {known_rates[0]:g}% to {known_rates[-1]:g}%; "
                f"lowest {min(known_rates):g}%."
                if known_rates
                else "No runs yet."
            ),
        },
        "results": {
            "type": "stacked",
            "labels": labels,
            "titles": titles,
            "unit": "tests",
            "series": [
                {"label": "Passed", "color": "pass", "values": [p["passed"] for p in points]},
                {"label": "Failed", "color": "fail", "values": [p["failed"] for p in points]},
                {"label": "Errors", "color": "error", "values": [p["errors"] for p in points]},
            ],
            "summary": (
                f"Results of {len(points)} runs: {sum(p['passed'] for p in points)} passed, "
                f"{sum(p['failed'] for p in points)} failed, {sum(p['errors'] for p in points)} errors."
            ),
        },
        "response_time": {
            "type": "line",
            "labels": labels,
            "titles": titles,
            "unit": "ms",
            "series": [
                {"label": "Average", "color": "series-1", "values": avg},
                {"label": "95th percentile", "color": "series-2", "values": p95},
            ],
            "summary": (
                f"Average response time per run between {min(known_avg):.0f} and {max(known_avg):.0f} ms."
                if known_avg
                else "No response times yet."
            ),
        },
        "slowest": {
            "type": "hbar",
            "labels": [f"{item['method']} {item['endpoint']}" for item in slowest],
            "unit": "ms",
            "series": [{"label": "Average", "color": "series-1", "values": [item["avg_ms"] for item in slowest]}],
            "summary": (
                "Slowest endpoints by average response time: "
                + "; ".join(f"{item['method']} {item['endpoint']} {item['avg_ms']:.0f} ms" for item in slowest)
                if slowest
                else "No endpoints yet."
            ),
        },
    }


@dashboard_bp.get("/api/docs")
def api_docs():
    response = make_response(render_template("api_docs.html"))
    response.headers["Content-Security-Policy"] = API_DOCS_CSP
    return response
