"""Command line interface (flask --app app ...), as wrapped by ./run.sh."""

import json
import socket

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import TestRun


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def cli(app):
    runner = app.test_cli_runner()

    def invoke(*args):
        return runner.invoke(args=list(args))

    return invoke


@pytest.fixture
def temporary_port(app):
    """No server running: CLI commands start (and stop) their own temporary one."""
    app.config["PORT"] = free_port()


def test_init_and_seed_are_idempotent(cli):
    assert "Database ready" in cli("init-db").output
    assert "Database ready" in cli("init-db").output
    assert "Demo data: 36 created, 0 updated, 0 already present" in cli("seed-demo").output
    assert "Demo data: 0 created, 0 updated, 36 already present" in cli("seed-demo").output


def test_import_suite_file(cli, tmp_path):
    path = tmp_path / "suite.json"
    path.write_text(
        json.dumps(
            {
                "suite": {"name": "Imported"},
                "test_cases": [
                    {"name": "One", "method": "GET", "url": "https://x.example.com", "expected": {"status_code": 200}}
                ],
            }
        )
    )
    result = cli("import-suite", str(path))
    assert result.exit_code == 0 and "2 created" in result.output
    assert "0 created" in cli("import-suite", str(path)).output


def test_import_suite_reports_invalid_definitions(cli, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"suite": {"name": "Bad"}, "test_cases": [{"name": "x", "method": "GET", "url": "nope"}]})
    )
    result = cli("import-suite", str(path))
    assert result.exit_code != 0
    assert "could not create test case 'x'" in result.output


def test_reset_db_restores_demo_data(app, cli, temporary_port):
    cli("seed-demo")
    assert cli("run-suite", "Mock API - Negative cases").exit_code == 0
    report_files = list(app.config["REPORTS_DIR"].glob("run-*"))
    assert len(report_files) == 2
    result = cli("reset-db", "--yes")
    assert result.exit_code == 0 and "2 report file(s) removed" in result.output
    with app.app_context():
        assert db.session.scalar(select(func.count(TestRun.id))) == 0


def test_serve_refuses_non_local_binding(app, cli):
    app.config["HOST"] = "0.0.0.0"
    result = cli("serve")
    assert result.exit_code != 0
    assert "Refusing to bind to 0.0.0.0" in result.output


def test_serve_banner_shows_a_browsable_address(app, cli, monkeypatch):
    """Inside Docker the server binds to 0.0.0.0, which a browser cannot open."""
    monkeypatch.setattr("waitress.serve", lambda *args, **kwargs: None)
    app.config.update(HOST="0.0.0.0", ALLOW_NON_LOCAL_BIND=True, PORT=free_port())
    result = cli("serve")
    assert result.exit_code == 0, result.output
    assert f"Open http://127.0.0.1:{app.config['PORT']}/ in your browser" in result.output
    assert "http://0.0.0.0" not in result.output


def test_serve_reports_a_busy_port(app, cli):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        app.config["PORT"] = busy.getsockname()[1]
        result = cli("serve")
    assert result.exit_code != 0
    assert "already in use" in result.output


def test_demo_command_checks_every_suite(cli, temporary_port):
    cli("seed-demo")
    result = cli("demo")
    assert result.exit_code == 0, result.output
    assert "via a temporary local server" in result.output
    assert sum(line.rstrip().endswith("as designed") for line in result.output.splitlines()) == 4
    assert "Demo finished: every suite behaved as designed." in result.output


def test_run_suite_exit_codes(cli, temporary_port):
    cli("seed-demo")
    passing = cli("run-suite", "Mock API - Core workflow")
    assert passing.exit_code == 0 and "PASSED - 11 passed" in passing.output
    failing = cli("run-suite", "Demo - Intentional failures")
    assert failing.exit_code == 1 and "FAILED - 0 passed, 4 failed" in failing.output
    missing = cli("run-suite", "No such suite")
    assert missing.exit_code == 1 and "No suite named 'No such suite'" in missing.output


def test_cli_and_rest_api_produce_the_same_results(app, client, cli, seeded):
    """The CLI talks to the running server through the REST API."""
    rest = client.post("/api/v1/runs", json={"suite_id": 1}).get_json()
    result = cli("run-suite", "1")
    assert result.exit_code == 0, result.output
    with app.app_context():
        cli_run = db.session.scalar(select(TestRun).order_by(TestRun.id.desc()))
        cli_results = [(r.test_case_name, r.status, r.status_code) for r in cli_run.results]
    rest_results = [(r["test_case_name"], r["status"], r["status_code"]) for r in rest["results"]]
    assert cli_results == rest_results
    assert cli_run.id == rest["id"] + 1
