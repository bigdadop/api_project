"""Complete runs of the demo suites against the mock API: execution, persistence, redaction, reports."""

import json

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import Environment, TestCase, TestResult, TestRun, TestSuite
from app.services import test_management as service
from app.services.runner import RunCoordinator, mark_interrupted_runs
from app.services.seed import seed_demo_data
from tests.helpers import MOCK_PASSWORD, MOCK_TOKEN

# What every demo suite is designed to do: (status, passed, failed, errors).
DESIGN = {
    "Mock API - Core workflow": ("passed", 11, 0, 0),
    "Mock API - Negative cases": ("passed", 8, 0, 0),
    "Demo - Intentional failures": ("failed", 0, 4, 0),
    "Demo - Safety guardrails": ("failed", 0, 0, 7),
}
SENSITIVE_VALUES = (MOCK_TOKEN, MOCK_PASSWORD, "mock-session-0001")


def run_suite(app, name, environment=None):
    with app.app_context():
        suite = db.session.scalar(select(TestSuite).where(TestSuite.name == name))
        run = RunCoordinator(app.config).run_suite(suite, environment, trigger="api")
        return run.id


def test_demo_suites_behave_as_designed(app, seeded):
    for name, (status, passed, failed, errors) in DESIGN.items():
        run_id = run_suite(app, name)
        with app.app_context():
            run = db.session.get(TestRun, run_id)
            summary = (run.status, run.passed, run.failed, run.errors)
            assert summary == (status, passed, failed, errors), [(r.test_case_name, r.summary) for r in run.results]


def test_guardrail_errors_explain_the_block(app, seeded):
    with app.app_context():
        run = db.session.get(TestRun, run_suite(app, "Demo - Safety guardrails"))
        codes = {result.test_case_name: result.error_code for result in run.results}
    assert codes == {
        "[Blocked] Redirect to a cloud metadata endpoint": "BLOCKED_DESTINATION",
        "[Blocked] Loopback service outside the mock API": "BLOCKED_DESTINATION",
        "[Blocked] Private network address": "BLOCKED_DESTINATION",
        "[Blocked] Host not on the allowlist": "HOST_NOT_ALLOWED",
        "[Blocked] Framework API through the mock exception": "BLOCKED_DESTINATION",
        "[Stopped] Redirect loop hits the redirect limit": "TOO_MANY_REDIRECTS",
        "[Stopped] Oversized response is rejected": "RESPONSE_TOO_LARGE",
    }


def test_results_are_persisted_with_expected_and_actual(app, seeded):
    run_id = run_suite(app, "Demo - Intentional failures")
    with app.app_context():
        assert db.session.scalar(select(func.count(TestResult.id)).where(TestResult.run_id == run_id)) == 4
        result = db.session.scalar(select(TestResult).where(TestResult.run_id == run_id, TestResult.position == 1))
        assert result.status == "failed" and result.status_code == 404
        status_check = result.validations[0]
        assert (status_check["check"], status_check["expected"], status_check["actual"]) == ("status_code", 200, 404)
        assert result.summary.startswith("2 of 2 check(s) failed: Expected status 200, got 404")
        assert result.request_snapshot["url"].endswith("/mock/api/products/9999")
        assert result.response_snapshot["status_code"] == 404
        assert result.started_at is not None and result.duration_ms > 0


def test_secrets_tokens_and_cookies_never_leave_redacted(app, seeded, client):
    run_id = run_suite(app, "Mock API - Core workflow")
    with app.app_context():
        run = db.session.get(TestRun, run_id)
        stored = json.dumps(run.to_dict())
        report_dir = app.config["REPORTS_DIR"]
        report_files = [(report_dir / f"run-{run_id}.{fmt}").read_text() for fmt in ("json", "html")]
    outputs = {
        "database": stored,
        "run API": client.get(f"/api/v1/runs/{run_id}").get_data(as_text=True),
        "dashboard": client.get(f"/runs/{run_id}").get_data(as_text=True),
        "json report": report_files[0],
        "html report": report_files[1],
    }
    for where, text in outputs.items():
        for value in SENSITIVE_VALUES:
            assert value not in text, f"{value!r} leaked into the {where}"
        assert "[REDACTED]" in text, where


def test_redaction_keeps_useful_context(app, seeded):
    run_id = run_suite(app, "Mock API - Core workflow")
    with app.app_context():
        results = {r.test_case_name: r for r in db.session.get(TestRun, run_id).results}
    profile = results["Read profile with a bearer token from secrets"]
    assert profile.request_snapshot["headers"]["Authorization"] == "Bearer [REDACTED]"
    login = results["Log in with a password from secrets"]
    assert login.request_snapshot["body"] == {"username": "demo", "password": "[REDACTED]"}
    assert '"token_type": "Bearer"' in login.response_snapshot["body"]
    cookie = dict(login.response_snapshot["headers"])["Set-Cookie"]
    assert cookie == "[REDACTED]"
    token_check = next(c for c in login.validations if c["target"] == "access_token")
    assert token_check["passed"] and token_check["actual"] == "[REDACTED]"


def test_missing_secret_errors_only_the_tests_that_use_it(app, seeded, monkeypatch):
    monkeypatch.delenv("APITF_SECRET_MOCK_TOKEN")
    run_id = run_suite(app, "Mock API - Core workflow")
    with app.app_context():
        run = db.session.get(TestRun, run_id)
        errors = {r.test_case_name: r.summary for r in run.results if r.status == "error"}
        assert run.passed == 9
    assert set(errors) == {"Read profile with a bearer token from secrets", "Echo sends query, headers and JSON body"}
    assert all("APITF_SECRET_MOCK_TOKEN" in summary for summary in errors.values())


def test_environment_override_changes_the_target(app, seeded):
    with app.app_context():
        staging = db.session.scalar(select(Environment).where(Environment.name.like("Staging%")))
        run = db.session.get(TestRun, run_suite(app, "Mock API - Negative cases", environment=staging))
        assert run.environment_name == staging.name
        assert run.errors == run.total  # staging.example.com is not allowlisted
        assert {r.error_code for r in run.results} == {"HOST_NOT_ALLOWED"}


def test_reports_are_written_for_every_run(app, seeded):
    run_id = run_suite(app, "Mock API - Negative cases")
    report = json.loads((app.config["REPORTS_DIR"] / f"run-{run_id}.json").read_text())
    assert report["summary"]["passed"] == 8
    assert len(report["results"]) == 8


def test_seeding_is_idempotent_and_follows_the_port(app, live_server):
    with app.app_context():
        first = seed_demo_data(app.config)
        counts = [db.session.scalar(select(func.count(model.id))) for model in (Environment, TestCase, TestSuite)]
        second = seed_demo_data(app.config)
        assert counts == [
            db.session.scalar(select(func.count(model.id))) for model in (Environment, TestCase, TestSuite)
        ]
        assert counts == [2, 30, 4]
        assert len(first.created) == 36 and not second.created and second.unchanged == 36

        app.config["PORT"] = 6123
        third = seed_demo_data(app.config)
        mock = service.find_environment_by_name("Local Mock API")
        assert mock.base_url == "http://127.0.0.1:6123/mock/api"
        assert len(third.updated) == 1


def test_seeding_keeps_user_edits(app, live_server):
    with app.app_context():
        seed_demo_data(app.config)
        case = db.session.scalar(select(TestCase).where(TestCase.name == "Health check responds OK"))
        case.description = "edited by the user"
        db.session.commit()
        seed_demo_data(app.config)
        assert db.session.get(TestCase, case.id).description == "edited by the user"


def test_interrupted_runs_are_marked_as_errors(app):
    with app.app_context():
        db.session.add(TestRun(kind="suite", target_name="x", status="running"))
        db.session.commit()
        assert mark_interrupted_runs() == 1
        run = db.session.scalar(select(TestRun))
        assert run.status == "error" and "Interrupted" in run.error_message


@pytest.mark.parametrize("trigger", ["api", "dashboard"])
def test_single_test_case_run_records_its_trigger(app, seeded, trigger):
    with app.app_context():
        case = db.session.scalar(select(TestCase).where(TestCase.name == "Health check responds OK"))
        env = service.find_environment_by_name("Local Mock API")
        run = RunCoordinator(app.config).run_test_case(case, env, trigger=trigger)
        assert (run.kind, run.trigger, run.status, run.test_case_id) == ("test_case", trigger, "passed", case.id)
