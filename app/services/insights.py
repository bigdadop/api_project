"""Trends and insights over run history, for the overview dashboard.

Everything is computed from data the framework already stores (``test_runs`` and
``test_results``); nothing new is recorded. All functions take a *window*: the
last N finished runs (optionally of one suite), oldest first, so charts read left
to right. These are plain statistics, not predictions:

* pass rate = tests passed / tests run (per run, and for the whole window);
* response time = average and 95th percentile (nearest-rank) per run;
* a saved test is **flaky** when its last results switch between passed and not
  passed at least twice. Whether the test or the API changed in between is not
  known, so it is a hint to look closer, not a verdict;
* a **slowest endpoint** is a method + URL (without the query string) ranked by
  its average response time in the window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import TestResult, TestRun

WINDOWS = (10, 30, 90)
FLAKY_LOOKBACK = 10  # results per test case inspected for flakiness
FLAKY_MIN_RESULTS = 4
FLAKY_MIN_FLIPS = 2


@dataclass
class Window:
    runs: list[TestRun]  # oldest first
    previous: list[TestRun] = field(default_factory=list)  # the window before, for comparisons


def load_window(size: int, suite_id: int | None = None) -> Window:
    """The last ``size`` finished runs and the ``size`` runs before them."""
    stmt = (
        select(TestRun)
        .where(TestRun.status != "running")
        .options(selectinload(TestRun.results))
        .order_by(TestRun.id.desc())
        .limit(size * 2)
    )
    if suite_id:
        stmt = stmt.where(TestRun.suite_id == suite_id)
    newest_first = list(db.session.scalars(stmt))
    return Window(runs=list(reversed(newest_first[:size])), previous=list(reversed(newest_first[size:])))


# --------------------------------------------------------------------------
# Per-run series (one point per run)
# --------------------------------------------------------------------------


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile: the smallest value with at least pct% of values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def run_points(runs: list[TestRun]) -> list[dict[str, Any]]:
    points = []
    for run in runs:
        times = [r.response_time_ms for r in run.results if r.response_time_ms is not None]
        points.append(
            {
                "id": run.id,
                "label": f"#{run.id}",
                "name": run.target_name,
                "started_at": run.started_at.isoformat(timespec="seconds") + "Z" if run.started_at else None,
                "status": run.status,
                "total": run.total,
                "passed": run.passed,
                "failed": run.failed,
                "errors": run.errors,
                "pass_rate": run.pass_rate,
                "avg_ms": round(sum(times) / len(times), 1) if times else None,
                "p95_ms": round(percentile(times, 95), 1) if times else None,
            }
        )
    return points


# --------------------------------------------------------------------------
# Headline numbers
# --------------------------------------------------------------------------


def _pass_rate(runs: list[TestRun]) -> float | None:
    total = sum(run.total for run in runs)
    return round(100.0 * sum(run.passed for run in runs) / total, 1) if total else None


def _avg_ms(runs: list[TestRun]) -> float | None:
    times = [r.response_time_ms for run in runs for r in run.results if r.response_time_ms is not None]
    return round(sum(times) / len(times), 1) if times else None


def kpis(window: Window) -> dict[str, Any]:
    """Headline numbers for the window, each with the change against the previous window."""
    rate, previous_rate = _pass_rate(window.runs), _pass_rate(window.previous)
    avg, previous_avg = _avg_ms(window.runs), _avg_ms(window.previous)
    tests = sum(run.total for run in window.runs)
    return {
        "runs": len(window.runs),
        "tests": tests,
        "pass_rate": rate,
        "pass_rate_delta": round(rate - previous_rate, 1) if rate is not None and previous_rate is not None else None,
        "avg_ms": avg,
        "avg_ms_delta_pct": (
            round(100.0 * (avg - previous_avg) / previous_avg, 1) if avg is not None and previous_avg else None
        ),
        "runs_passed": sum(1 for run in window.runs if run.status == "passed"),
    }


# --------------------------------------------------------------------------
# Slowest endpoints and flaky tests
# --------------------------------------------------------------------------


def _endpoint(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")) or url


def slowest_endpoints(window: Window, limit: int = 5) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[float]] = {}
    for run in window.runs:
        for result in run.results:
            if result.response_time_ms is not None:
                groups.setdefault((result.method, _endpoint(result.url)), []).append(result.response_time_ms)
    ranked = sorted(
        (
            {
                "method": method,
                "endpoint": endpoint,
                "avg_ms": round(sum(times) / len(times), 1),
                "max_ms": round(max(times), 1),
                "count": len(times),
            }
            for (method, endpoint), times in groups.items()
        ),
        key=lambda item: item["avg_ms"],
        reverse=True,
    )
    return ranked[:limit]


def flaky_tests(lookback: int = FLAKY_LOOKBACK) -> list[dict[str, Any]]:
    """Saved test cases whose recent results keep switching between passed and not passed."""
    case_ids = db.session.scalars(
        select(TestResult.test_case_id).where(TestResult.test_case_id.is_not(None)).distinct()
    ).all()
    flaky = []
    for case_id in case_ids:
        newest_first = list(
            db.session.scalars(
                select(TestResult)
                .where(TestResult.test_case_id == case_id)
                .order_by(TestResult.id.desc())
                .limit(lookback)
            )
        )
        if len(newest_first) < FLAKY_MIN_RESULTS:
            continue
        outcomes = [result.status == "passed" for result in reversed(newest_first)]
        flips = sum(1 for before, after in zip(outcomes, outcomes[1:], strict=False) if before != after)
        if flips >= FLAKY_MIN_FLIPS:
            flaky.append(
                {
                    "test_case_id": case_id,
                    "name": newest_first[0].test_case_name,
                    "flips": flips,
                    "results": len(outcomes),
                    "passed": sum(outcomes),
                    "history": ["passed" if ok else "not passed" for ok in outcomes],
                    "last_status": newest_first[0].status,
                }
            )
    return sorted(flaky, key=lambda item: (-item["flips"], item["name"]))
