"""Report generation: JSON structure, HTML escaping and file output."""

import json

import pytest

from app.extensions import db
from app.models import TestResult, TestRun, utcnow
from app.services.reports import REPORT_FORMAT, build_report, render_html_report, report_content, write_reports

XSS = "<script>alert('x')</script>"


@pytest.fixture
def finished_run(app):
    with app.app_context():
        run = TestRun(
            kind="suite",
            target_name=f"Suite {XSS}",
            trigger="api",
            status="failed",
            total=2,
            passed=1,
            failed=1,
            errors=0,
            started_at=utcnow(),
            finished_at=utcnow(),
            duration_ms=42.0,
        )
        run.results = [
            TestResult(
                position=1,
                test_case_name="Passes",
                method="GET",
                url="http://127.0.0.1/mock/api/health",
                status="passed",
                status_code=200,
                response_time_ms=5.0,
                summary="All 1 check(s) passed",
                validations=[
                    {
                        "check": "status_code",
                        "target": None,
                        "passed": True,
                        "expected": 200,
                        "actual": 200,
                        "message": "ok",
                    }
                ],
                request_snapshot={"method": "GET", "url": "http://x", "headers": {}, "body": None},
                response_snapshot={"status_code": 200, "reason": "OK", "headers": [], "body": XSS, "size_bytes": 10},
            ),
            TestResult(
                position=2,
                test_case_name=XSS,
                method="POST",
                url="http://127.0.0.1/mock/api/products",
                status="failed",
                status_code=422,
                summary="1 of 1 check(s) failed: Expected status 201, got 422",
                validations=[
                    {
                        "check": "status_code",
                        "target": None,
                        "passed": False,
                        "expected": 201,
                        "actual": 422,
                        "message": "Expected status 201, got 422",
                    }
                ],
                request_snapshot={},
            ),
        ]
        db.session.add(run)
        db.session.commit()
        yield run


def test_json_report_structure(app, finished_run):
    with app.app_context():
        run = db.session.get(TestRun, finished_run.id)
        report = build_report(run)
    assert report["report_format"] == REPORT_FORMAT
    assert report["summary"] == {
        "status": "failed",
        "total": 2,
        "passed": 1,
        "failed": 1,
        "errors": 0,
        "pass_rate": 50.0,
        "duration_ms": 42.0,
    }
    assert [result["status"] for result in report["results"]] == ["passed", "failed"]
    failed = report["results"][1]["validations"][0]
    assert (failed["expected"], failed["actual"], failed["passed"]) == (201, 422, False)
    json.dumps(report)  # fully serializable


def test_html_report_escapes_captured_content(app, finished_run):
    with app.app_context():
        html = render_html_report(db.session.get(TestRun, finished_run.id))
    assert XSS not in html
    assert "&lt;script&gt;" in html
    assert "<script" not in html.lower()  # the report never contains scripts
    assert "Expected status 201, got 422" in html


def test_reports_are_written_and_served_from_disk(app, finished_run):
    with app.app_context():
        run = db.session.get(TestRun, finished_run.id)
        json_path, html_path = write_reports(run)
        assert json.loads(json_path.read_text())["run"]["id"] == run.id
        assert html_path.read_text().startswith("<!doctype html>")
        json_path.unlink()
        regenerated = report_content(run, "json")  # missing files are regenerated on demand
        assert json.loads(regenerated)["run"]["id"] == run.id
        assert json_path.exists()
    assert not list(json_path.parent.glob(".*.tmp"))  # atomic writes leave no temp files
