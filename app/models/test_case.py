"""Test case and test suite models."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import TimestampMixin, isoformat
from .environment import Environment


class TestCase(TimestampMixin, db.Model):
    """A single HTTP request plus the expectations its response must meet."""

    __tablename__ = "test_cases"
    __test__ = False  # keep pytest from collecting this class

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    method: Mapped[str] = mapped_column(String(10))
    url: Mapped[str] = mapped_column(String(2048))
    headers: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    query_params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    body: Mapped[Any] = mapped_column(JSON, nullable=True)
    timeout_seconds: Mapped[float] = mapped_column(Float)
    follow_redirects: Mapped[bool] = mapped_column(Boolean, default=False)
    expected: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    suite_links: Mapped[list[SuiteTestCase]] = relationship(
        back_populates="test_case", cascade="all, delete-orphan", passive_deletes=True
    )

    def definition(self) -> dict[str, Any]:
        """The fields that define the request and its expectations."""
        return {
            "name": self.name,
            "description": self.description or "",
            "method": self.method,
            "url": self.url,
            "headers": dict(self.headers or {}),
            "query_params": dict(self.query_params or {}),
            "body": self.body,
            "timeout_seconds": self.timeout_seconds,
            "follow_redirects": bool(self.follow_redirects),
            "expected": dict(self.expected or {}),
            "tags": list(self.tags or []),
        }

    def to_dict(self) -> dict[str, Any]:
        data = {"id": self.id, **self.definition()}
        data["suite_ids"] = sorted(link.suite_id for link in self.suite_links)
        data["created_at"] = isoformat(self.created_at)
        data["updated_at"] = isoformat(self.updated_at)
        return data

    def __repr__(self) -> str:
        return f"<TestCase {self.id} {self.method} {self.name!r}>"


class TestSuite(TimestampMixin, db.Model):
    """An ordered, reusable group of test cases."""

    __tablename__ = "test_suites"
    __test__ = False

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    environment_id: Mapped[int | None] = mapped_column(
        ForeignKey("environments.id", ondelete="SET NULL"), nullable=True
    )

    environment: Mapped[Environment | None] = relationship()
    links: Mapped[list[SuiteTestCase]] = relationship(
        back_populates="suite",
        cascade="all, delete-orphan",
        order_by="SuiteTestCase.position",
        passive_deletes=True,
    )

    @property
    def test_cases(self) -> list[TestCase]:
        return [link.test_case for link in self.links]

    def to_dict(self, include_cases: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "environment_id": self.environment_id,
            "environment_name": self.environment.name if self.environment else None,
            "test_case_ids": [link.test_case_id for link in self.links],
            "created_at": isoformat(self.created_at),
            "updated_at": isoformat(self.updated_at),
        }
        if include_cases:
            data["test_cases"] = [
                {"id": case.id, "name": case.name, "method": case.method, "url": case.url} for case in self.test_cases
            ]
        return data

    def __repr__(self) -> str:
        return f"<TestSuite {self.id} {self.name!r}>"


class SuiteTestCase(db.Model):
    """Association between a suite and a test case, with execution order."""

    __tablename__ = "suite_test_cases"

    suite_id: Mapped[int] = mapped_column(ForeignKey("test_suites.id", ondelete="CASCADE"), primary_key=True)
    test_case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)

    suite: Mapped[TestSuite] = relationship(back_populates="links")
    test_case: Mapped[TestCase] = relationship(back_populates="suite_links")
