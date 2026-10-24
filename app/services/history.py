"""Queries over execution history used by the API and the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select

from ..errors import NotFoundError
from ..extensions import db
from ..models import Environment, TestCase, TestResult, TestRun, TestSuite


@dataclass
class RunPage:
    items: list[TestRun]
    total: int
    limit: int
    offset: int

    @property
    def page(self) -> int:
        return self.offset // self.limit + 1

    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.limit))


def get_run(run_id: int) -> TestRun:
    run = db.session.get(TestRun, run_id)
    if run is None:
        raise NotFoundError(f"Run {run_id} was not found")
    return run


def query_runs(
    *,
    status: str | None = None,
    suite_id: int | None = None,
    kind: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> RunPage:
    stmt = select(TestRun)
    if status:
        stmt = stmt.where(TestRun.status == status)
    if suite_id:
        stmt = stmt.where(TestRun.suite_id == suite_id)
    if kind:
        stmt = stmt.where(TestRun.kind == kind)
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = list(db.session.scalars(stmt.order_by(TestRun.id.desc()).limit(limit).offset(offset)))
    return RunPage(items=items, total=total, limit=limit, offset=offset)


def recent_results_for_case(case_id: int, limit: int = 10) -> list[TestResult]:
    stmt = select(TestResult).where(TestResult.test_case_id == case_id).order_by(TestResult.id.desc()).limit(limit)
    return list(db.session.scalars(stmt))


def dashboard_stats(recent: int = 20) -> dict[str, Any]:
    """Counts for the overview page, including the pass rate of recent runs."""
    recent_runs = list(
        db.session.scalars(select(TestRun).where(TestRun.status != "running").order_by(TestRun.id.desc()).limit(recent))
    )
    tests_total = sum(run.total for run in recent_runs)
    tests_passed = sum(run.passed for run in recent_runs)
    return {
        "test_cases": db.session.scalar(select(func.count(TestCase.id))) or 0,
        "suites": db.session.scalar(select(func.count(TestSuite.id))) or 0,
        "environments": db.session.scalar(select(func.count(Environment.id))) or 0,
        "runs": db.session.scalar(select(func.count(TestRun.id))) or 0,
        "recent_runs": len(recent_runs),
        "recent_runs_passed": sum(1 for run in recent_runs if run.status == "passed"),
        "recent_tests_total": tests_total,
        "recent_tests_passed": tests_passed,
        "recent_pass_rate": round(100.0 * tests_passed / tests_total, 1) if tests_total else None,
    }
