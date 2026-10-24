"""Create, read, update and delete test cases, suites and environments.

Both the REST API and the dashboard call these functions, so validation,
uniqueness rules and error messages are identical in both interfaces.
"""

from __future__ import annotations

from typing import Any

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..errors import ConflictError, NotFoundError, ValidationError
from ..extensions import db
from ..models import Environment, SuiteTestCase, TestCase, TestSuite
from .definitions import validate_environment, validate_suite, validate_test_case


def _limits() -> dict[str, float]:
    config = current_app.config
    return {"max_timeout": config["MAX_TIMEOUT_SECONDS"], "default_timeout": config["DEFAULT_TIMEOUT_SECONDS"]}


def _ensure_unique_name(model: type, name: str, label: str, exclude_id: int | None = None) -> None:
    stmt = select(model.id).where(func.lower(model.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(model.id != exclude_id)
    if db.session.scalar(stmt) is not None:
        raise ConflictError(f"{label.capitalize()} '{name}' already exists", code="DUPLICATE_NAME")


def _commit(label: str) -> None:
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ConflictError(f"The {label} conflicts with an existing record", code="DUPLICATE_NAME") from None


# --------------------------------------------------------------------------
# Test cases
# --------------------------------------------------------------------------


def list_test_cases(search: str | None = None, tag: str | None = None, method: str | None = None) -> list[TestCase]:
    stmt = select(TestCase).order_by(TestCase.id)  # creation order
    if search:
        stmt = stmt.where(
            TestCase.name.icontains(search, autoescape=True) | TestCase.url.icontains(search, autoescape=True)
        )
    if method:
        stmt = stmt.where(TestCase.method == method.upper())
    cases = list(db.session.scalars(stmt))
    if tag:
        cases = [case for case in cases if tag.lower() in (case.tags or [])]
    return cases


def all_tags() -> list[str]:
    tags: set[str] = set()
    for case_tags in db.session.scalars(select(TestCase.tags)):
        tags.update(case_tags or [])
    return sorted(tags)


def get_test_case(case_id: int) -> TestCase:
    case = db.session.get(TestCase, case_id)
    if case is None:
        raise NotFoundError(f"Test case {case_id} was not found")
    return case


def create_test_case(payload: Any) -> TestCase:
    data = validate_test_case(payload, **_limits())
    _ensure_unique_name(TestCase, data["name"], "test case")
    case = TestCase(**data)
    db.session.add(case)
    _commit("test case")
    return case


def update_test_case(case_id: int, payload: Any) -> TestCase:
    case = get_test_case(case_id)
    data = validate_test_case(payload, **_limits())
    _ensure_unique_name(TestCase, data["name"], "test case", exclude_id=case.id)
    for key, value in data.items():
        setattr(case, key, value)
    _commit("test case")
    return case


def delete_test_case(case_id: int) -> None:
    """Delete a test case. It is removed from suites; run history keeps its snapshot."""
    db.session.delete(get_test_case(case_id))
    db.session.commit()


# --------------------------------------------------------------------------
# Suites
# --------------------------------------------------------------------------


def list_suites() -> list[TestSuite]:
    return list(db.session.scalars(select(TestSuite).order_by(TestSuite.id)))  # creation order


def get_suite(suite_id: int) -> TestSuite:
    suite = db.session.get(TestSuite, suite_id)
    if suite is None:
        raise NotFoundError(f"Suite {suite_id} was not found")
    return suite


def create_suite(payload: Any) -> TestSuite:
    data = validate_suite(payload)
    _ensure_unique_name(TestSuite, data["name"], "suite")
    cases = _resolve_suite_cases(data)
    suite = TestSuite(name=data["name"], description=data["description"], environment_id=data["environment_id"])
    suite.links = [SuiteTestCase(test_case=case, position=pos) for pos, case in enumerate(cases, start=1)]
    db.session.add(suite)
    _commit("suite")
    return suite


def update_suite(suite_id: int, payload: Any) -> TestSuite:
    suite = get_suite(suite_id)
    data = validate_suite(payload)
    _ensure_unique_name(TestSuite, data["name"], "suite", exclude_id=suite.id)
    cases = _resolve_suite_cases(data)
    suite.name = data["name"]
    suite.description = data["description"]
    suite.environment_id = data["environment_id"]
    # Remove the old links first: re-adding a (suite, test case) pair in the
    # same flush would otherwise collide on the composite primary key.
    suite.links.clear()
    db.session.flush()
    suite.links.extend(SuiteTestCase(test_case=case, position=pos) for pos, case in enumerate(cases, start=1))
    _commit("suite")
    return suite


def delete_suite(suite_id: int) -> None:
    db.session.delete(get_suite(suite_id))
    db.session.commit()


def _resolve_suite_cases(data: dict[str, Any]) -> list[TestCase]:
    """Check the referenced environment and test cases exist; return cases in order."""
    environment_id = data["environment_id"]
    if environment_id is not None and db.session.get(Environment, environment_id) is None:
        raise ValidationError(
            f"Environment {environment_id} does not exist",
            code="INVALID_SUITE",
            details=[{"field": "environment_id", "message": f"Environment {environment_id} does not exist"}],
        )
    ids = data["test_case_ids"]
    cases = {case.id: case for case in db.session.scalars(select(TestCase).where(TestCase.id.in_(ids)))}
    missing = [case_id for case_id in ids if case_id not in cases]
    if missing:
        raise ValidationError(
            f"Unknown test case id(s): {', '.join(map(str, missing))}",
            code="INVALID_SUITE",
            details=[{"field": "test_case_ids", "message": f"Unknown test case id(s): {missing}"}],
        )
    return [cases[case_id] for case_id in ids]


# --------------------------------------------------------------------------
# Environments
# --------------------------------------------------------------------------


def list_environments() -> list[Environment]:
    return list(db.session.scalars(select(Environment).order_by(Environment.name)))


def get_environment(environment_id: int) -> Environment:
    environment = db.session.get(Environment, environment_id)
    if environment is None:
        raise NotFoundError(f"Environment {environment_id} was not found")
    return environment


def find_environment_by_name(name: str) -> Environment | None:
    return db.session.scalar(select(Environment).where(func.lower(Environment.name) == name.lower()))


def create_environment(payload: Any) -> Environment:
    data = validate_environment(payload)
    _ensure_unique_name(Environment, data["name"], "environment")
    environment = Environment(**data)
    db.session.add(environment)
    _commit("environment")
    return environment


def update_environment(environment_id: int, payload: Any) -> Environment:
    environment = get_environment(environment_id)
    data = validate_environment(payload)
    _ensure_unique_name(Environment, data["name"], "environment", exclude_id=environment.id)
    for key, value in data.items():
        setattr(environment, key, value)
    _commit("environment")
    return environment


def delete_environment(environment_id: int) -> None:
    """Delete an environment; suites that used it as default keep working without one."""
    db.session.delete(get_environment(environment_id))
    db.session.commit()
