"""Idempotent loading of demo data and suite definition files from ``test_data/``.

* Records are matched by name: existing environments, test cases and suites
  are left untouched, so seeding never duplicates data or overwrites edits.
* The one managed value is the base URL of environments declared with
  ``"base_url": "${MOCK_API_BASE_URL}"`` - it is kept in sync with the
  configured port so the demo keeps working when ``APITF_PORT`` changes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ..config import PROJECT_ROOT, mock_api_base_url
from ..errors import AppError
from ..extensions import db
from ..models import TestCase, TestSuite
from .test_management import create_environment, create_suite, create_test_case, find_environment_by_name

TEST_DATA_DIR = PROJECT_ROOT / "test_data"
MOCK_BASE_URL_PLACEHOLDER = "${MOCK_API_BASE_URL}"


class SeedError(Exception):
    pass


@dataclass
class SeedReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: int = 0

    def describe(self) -> str:
        parts = [f"{len(self.created)} created", f"{len(self.updated)} updated", f"{self.unchanged} already present"]
        return ", ".join(parts)


def seed_demo_data(config: Mapping[str, Any], data_dir: Path = TEST_DATA_DIR) -> SeedReport:
    report = SeedReport()
    environments = _load_json(data_dir / "environments.json")
    for spec in environments.get("environments", []):
        _seed_environment(spec, config, report)
    for path in sorted((data_dir / "suites").glob("*.json")):
        import_suite_file(path, report)
    return report


def import_suite_file(path: Path, report: SeedReport | None = None) -> SeedReport:
    """Import one suite file (``{"suite": {...}, "test_cases": [...]}``)."""
    report = report or SeedReport()
    data = _load_json(path)
    if not isinstance(data.get("suite"), dict) or not isinstance(data.get("test_cases"), list):
        raise SeedError(f"{path.name}: expected an object with 'suite' and 'test_cases'")

    case_ids: list[int] = []
    for spec in data["test_cases"]:
        name = spec.get("name", "")
        existing = db.session.scalar(select(TestCase).where(func.lower(TestCase.name) == name.lower()))
        if existing is None:
            existing = _create(create_test_case, spec, path, f"test case '{name}'")
            report.created.append(f"test case '{name}'")
        else:
            report.unchanged += 1
        case_ids.append(existing.id)

    suite_spec = data["suite"]
    name = suite_spec.get("name", "")
    if db.session.scalar(select(TestSuite).where(func.lower(TestSuite.name) == name.lower())) is not None:
        report.unchanged += 1
        return report
    environment = find_environment_by_name(suite_spec["environment"]) if suite_spec.get("environment") else None
    payload = {
        "name": name,
        "description": suite_spec.get("description", ""),
        "environment_id": environment.id if environment else None,
        "test_case_ids": case_ids,
    }
    _create(create_suite, payload, path, f"suite '{name}'")
    report.created.append(f"suite '{name}'")
    return report


def _seed_environment(spec: dict[str, Any], config: Mapping[str, Any], report: SeedReport) -> None:
    spec = dict(spec)
    managed = spec.get("base_url") == MOCK_BASE_URL_PLACEHOLDER
    if managed:
        spec["base_url"] = mock_api_base_url(config)
    existing = find_environment_by_name(spec.get("name", ""))
    if existing is None:
        _create(create_environment, spec, Path("environments.json"), f"environment '{spec.get('name')}'")
        report.created.append(f"environment '{spec['name']}'")
    elif managed and existing.base_url != spec["base_url"]:
        existing.base_url = spec["base_url"]
        db.session.commit()
        report.updated.append(f"environment '{existing.name}' base URL -> {existing.base_url}")
    else:
        report.unchanged += 1


def _create(factory, payload: dict[str, Any], path: Path, label: str):
    try:
        return factory(payload)
    except AppError as exc:
        db.session.rollback()
        raise SeedError(f"{path.name}: could not create {label}: {exc.message}") from exc


def _load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SeedError(f"Seed file not found: {path}") from None
    except ValueError as exc:
        raise SeedError(f"{path.name} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise SeedError(f"{path.name} must contain a JSON object")
    return data
