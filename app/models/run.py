"""Execution history: test runs and per-test results."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import isoformat, utcnow

RUN_STATUSES = ("running", "passed", "failed", "error")
RESULT_STATUSES = ("passed", "failed", "error")
RUN_KINDS = ("suite", "test_case", "adhoc")
RUN_TRIGGERS = ("api", "dashboard")


class TestRun(db.Model):
    """One execution of a suite, a saved test case, or an ad-hoc definition.

    Names are copied into the run so history stays readable after the suite,
    test case or environment is renamed or deleted.
    """

    __tablename__ = "test_runs"
    __test__ = False

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    suite_id: Mapped[int | None] = mapped_column(
        ForeignKey("test_suites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    test_case_id: Mapped[int | None] = mapped_column(ForeignKey("test_cases.id", ondelete="SET NULL"), nullable=True)
    target_name: Mapped[str] = mapped_column(String(200))
    environment_id: Mapped[int | None] = mapped_column(
        ForeignKey("environments.id", ondelete="SET NULL"), nullable=True
    )
    environment_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    trigger: Mapped[str] = mapped_column(String(20), default="api")
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    results: Mapped[list[TestResult]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="TestResult.position",
        passive_deletes=True,
    )

    @property
    def pass_rate(self) -> float | None:
        if not self.total:
            return None
        return round(100.0 * self.passed / self.total, 1)

    def summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "target_name": self.target_name,
            "suite_id": self.suite_id,
            "test_case_id": self.test_case_id,
            "environment_id": self.environment_id,
            "environment_name": self.environment_name,
            "trigger": self.trigger,
            "status": self.status,
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "pass_rate": self.pass_rate,
            "error_message": self.error_message,
            "started_at": isoformat(self.started_at),
            "finished_at": isoformat(self.finished_at),
            "duration_ms": self.duration_ms,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.summary_dict()
        data["results"] = [result.to_dict() for result in self.results]
        return data

    def __repr__(self) -> str:
        return f"<TestRun {self.id} {self.status}>"


class TestResult(db.Model):
    """Outcome of one test case within a run.

    Everything stored here has already been passed through the redactor:
    URLs, headers, bodies, validation values and error messages.
    """

    __tablename__ = "test_results"
    __test__ = False

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("test_runs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    test_case_id: Mapped[int | None] = mapped_column(
        ForeignKey("test_cases.id", ondelete="SET NULL"), nullable=True, index=True
    )
    test_case_name: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(10))
    url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_time_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    validations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    request_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    response_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    run: Mapped[TestRun] = relationship(back_populates="results")

    @property
    def checks_passed(self) -> int:
        return sum(1 for check in self.validations or [] if check.get("passed"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "position": self.position,
            "test_case_id": self.test_case_id,
            "test_case_name": self.test_case_name,
            "method": self.method,
            "url": self.url,
            "status": self.status,
            "status_code": self.status_code,
            "response_time_ms": self.response_time_ms,
            "duration_ms": self.duration_ms,
            "summary": self.summary,
            "error_code": self.error_code,
            "validations": list(self.validations or []),
            "request": dict(self.request_snapshot or {}),
            "response": dict(self.response_snapshot) if self.response_snapshot else None,
            "started_at": isoformat(self.started_at),
        }

    def __repr__(self) -> str:
        return f"<TestResult {self.id} {self.status}>"
