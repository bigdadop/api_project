"""Trend statistics for the overview dashboard, on hand-made run history."""

import pytest

from app.extensions import db
from app.models import TestCase, TestResult, TestRun
from app.services import insights


def add_run(statuses, times, *, suite_id=None, case_ids=None, url="https://api.example.com/items?page=1"):
    run = TestRun(
        kind="suite" if suite_id else "adhoc",
        target_name="Demo",
        suite_id=suite_id,
        trigger="api",
        status="passed" if all(s == "passed" for s in statuses) else "failed",
        total=len(statuses),
        passed=statuses.count("passed"),
        failed=statuses.count("failed"),
        errors=statuses.count("error"),
    )
    for position, (status, ms) in enumerate(zip(statuses, times, strict=True), start=1):
        run.results.append(
            TestResult(
                position=position,
                test_case_id=(case_ids or [None] * len(statuses))[position - 1],
                test_case_name=f"Case {position}",
                method="GET",
                url=url,
                status=status,
                response_time_ms=ms,
            )
        )
    db.session.add(run)
    db.session.commit()
    return run


def make_case(name):
    return TestCase(name=name, method="GET", url="https://x.example", timeout_seconds=10, expected={"status_code": 200})


@pytest.fixture
def ctx(app):
    with app.app_context():
        yield


def test_percentile_is_nearest_rank():
    assert insights.percentile([], 95) is None
    assert insights.percentile([10], 95) == 10
    assert insights.percentile(list(range(1, 101)), 95) == 95
    assert insights.percentile([1, 2, 3, 4], 50) == 2


def test_window_is_oldest_first_and_excludes_running(ctx):
    for _ in range(5):
        add_run(["passed"], [10])
    db.session.add(TestRun(kind="adhoc", target_name="busy", trigger="api", status="running"))
    db.session.commit()
    window = insights.load_window(3)
    assert [run.id for run in window.runs] == [3, 4, 5]
    assert [run.id for run in window.previous] == [1, 2]


def test_run_points_and_kpis_compare_with_the_previous_window(ctx):
    add_run(["passed", "failed"], [100, 300])  # previous window: 50 %, avg 200 ms
    add_run(["passed", "passed"], [50, 150])  # current window: 100 %, avg 100 ms
    window = insights.load_window(1)
    [point] = insights.run_points(window.runs)
    assert (point["pass_rate"], point["avg_ms"], point["p95_ms"]) == (100.0, 100.0, 150.0)
    numbers = insights.kpis(window)
    assert numbers["pass_rate"] == 100.0 and numbers["pass_rate_delta"] == 50.0
    assert numbers["avg_ms"] == 100.0 and numbers["avg_ms_delta_pct"] == -50.0
    assert numbers["runs"] == 1 and numbers["tests"] == 2


def test_kpis_without_history(ctx):
    numbers = insights.kpis(insights.load_window(10))
    assert numbers["runs"] == 0 and numbers["pass_rate"] is None and numbers["pass_rate_delta"] is None


def test_slowest_endpoints_ignore_the_query_string(ctx):
    add_run(["passed", "passed"], [100, 300], url="https://api.example.com/slow?x=1")
    add_run(["passed"], [20], url="https://api.example.com/fast?x=2")
    ranked = insights.slowest_endpoints(insights.load_window(10))
    assert [(item["endpoint"], item["avg_ms"], item["count"]) for item in ranked] == [
        ("https://api.example.com/slow", 200.0, 2),
        ("https://api.example.com/fast", 20.0, 1),
    ]


def test_suite_filter(ctx):
    case = make_case("c")
    db.session.add(case)
    db.session.commit()
    add_run(["passed"], [10])
    add_run(["failed"], [10], suite_id=None)
    assert len(insights.load_window(10).runs) == 2
    assert insights.load_window(10, suite_id=99).runs == []


def test_flaky_tests_need_repeated_flips(ctx):
    stable = make_case("stable")
    flaky = make_case("flaky")
    db.session.add_all([stable, flaky])
    db.session.commit()
    pattern = [
        ("passed", "passed"),
        ("passed", "failed"),
        ("passed", "passed"),
        ("passed", "error"),
        ("passed", "passed"),
    ]
    for stable_status, flaky_status in pattern:
        add_run([stable_status, flaky_status], [10, 10], case_ids=[stable.id, flaky.id])
    [result] = insights.flaky_tests()
    assert result["name"] == "Case 2" and result["test_case_id"] == flaky.id
    assert result["flips"] == 4 and result["results"] == 5 and result["passed"] == 3
    assert result["history"][:2] == ["passed", "not passed"]


def test_too_few_results_are_not_called_flaky(ctx):
    case = make_case("new")
    db.session.add(case)
    db.session.commit()
    for status in ["passed", "failed", "passed"]:
        add_run([status], [10], case_ids=[case.id])
    assert insights.flaky_tests() == []


# -- Overview dashboard ---------------------------------------------------------------


def chart_data(html):
    """Every data-chart attribute on the page, parsed back from JSON."""
    import html as html_lib
    import json
    import re

    return {
        chart_id: json.loads(html_lib.unescape(raw))
        for chart_id, raw in re.findall(r'<canvas id="([\w-]+)"[^>]*data-chart=\'([^\']*)\'', html)
    }


def test_overview_charts_carry_the_run_data(app, client):
    with app.app_context():
        add_run(["passed", "failed"], [100, 300])
        add_run(["passed", "passed", "error"], [50, 150, None])
    html = client.get("/").get_data(as_text=True)
    charts = chart_data(html)
    assert set(charts) == {"chart-pass-rate", "chart-results", "chart-response-time", "chart-slowest"}
    assert charts["chart-pass-rate"]["series"][0]["values"] == [50.0, 66.7]
    assert [s["values"] for s in charts["chart-results"]["series"]] == [[1, 2], [1, 0], [0, 1]]
    assert charts["chart-response-time"]["series"][0]["values"] == [200.0, 100.0]
    assert "Pass rate over 2 runs, from 50% to 66.7%" in charts["chart-pass-rate"]["summary"]
    assert html.count("View as table") == 4
    assert "/static/vendor/chartjs/chart.umd.min.js" in html and "/static/js/charts.js" in html


def test_overview_with_one_run_asks_for_another(app, client):
    with app.app_context():
        add_run(["passed"], [10])
    html = client.get("/").get_data(as_text=True)
    assert chart_data(html) == {} and "charts need at least two runs" in html


def test_overview_window_and_suite_filters(app, client):
    with app.app_context():
        for _ in range(12):
            add_run(["passed"], [10])
    html = client.get("/?window=10").get_data(as_text=True)
    assert len(chart_data(html)["chart-pass-rate"]["labels"]) == 10
    assert 'aria-current="true">10</a>' in html
    html = client.get("/?window=7").get_data(as_text=True)  # not offered: falls back to 30
    assert len(chart_data(html)["chart-pass-rate"]["labels"]) == 12
    assert "charts need" not in client.get("/?suite=999").get_data(as_text=True)  # unknown suite = all runs


def test_kpis_show_change_against_the_previous_window(app, client):
    with app.app_context():
        for _ in range(10):
            add_run(["failed"], [200])
        for _ in range(10):
            add_run(["passed"], [100])
    html = client.get("/?window=10").get_data(as_text=True)
    assert 'data-count="100.0"' in html and "100.0 pts" in html and "delta-good" in html
    assert "50.0%" in html  # response time halved: shown as a good change


def test_charts_script_is_only_loaded_on_the_overview(client):
    assert "chart.umd.min.js" not in client.get("/runs").get_data(as_text=True)
    assert client.get("/static/vendor/chartjs/chart.umd.min.js").status_code == 200
