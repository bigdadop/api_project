"""Command line interface: ``flask --app app <command>`` (wrapped by ``./run.sh``).

Commands
    init-db       create database tables (idempotent)
    seed-demo     load demo environments, test cases and suites (idempotent)
    reset-db      delete all data and reports, then re-seed the demo data
    import-suite  import a suite definition file (same format as test_data/suites)
    serve         start the web app with Waitress on 127.0.0.1
    run-suite     run one suite through the REST API; exit code 1 unless it passes
    demo          run all demo suites and check they behave as designed
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import click
import requests
from flask import Flask, current_app
from flask.cli import with_appcontext
from werkzeug.serving import make_server

from .config import MOCK_API_HOST, PROJECT_ROOT, mock_api_base_url
from .extensions import db
from .services.runner import mark_interrupted_runs
from .services.seed import SeedError, import_suite_file, seed_demo_data
from .services.target_policy import TargetPolicy

# What each bundled demo suite is designed to do.
DEMO_SUITES = {
    "Mock API - Core workflow": "pass",
    "Mock API - Negative cases": "pass",
    "Demo - Intentional failures": "fail",
    "Demo - Safety guardrails": "error",
}
_EXPECTATION_TEXT = {"pass": "all pass", "fail": "all fail", "error": "all blocked"}
_STATUS_COLORS = {"passed": "green", "failed": "red", "error": "yellow", "running": "blue"}


def register_cli(app: Flask) -> None:
    for command in (
        init_db_command,
        seed_demo_command,
        reset_db_command,
        import_suite_command,
        serve_command,
        run_suite_command,
        demo_command,
    ):
        app.cli.add_command(command)


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------


@click.command("init-db")
@with_appcontext
def init_db_command() -> None:
    """Create the database tables (safe to run repeatedly)."""
    db.create_all()
    click.echo(f"Database ready: {_display_path(_database_path())}")


@click.command("seed-demo")
@with_appcontext
def seed_demo_command() -> None:
    """Load the demo environments, test cases and suites from test_data/ (idempotent)."""
    try:
        report = seed_demo_data(current_app.config)
    except SeedError as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(f"Demo data: {report.describe()}")
    for item in report.updated:
        click.echo(f"  updated {item}")


@click.command("reset-db")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
@with_appcontext
def reset_db_command(yes: bool) -> None:
    """Delete ALL data and report files, then re-seed the demo data."""
    if not yes:
        click.confirm("This deletes every test case, suite, environment, run and report file. Continue?", abort=True)
    db.drop_all()
    db.create_all()
    removed = 0
    for path in Path(current_app.config["REPORTS_DIR"]).glob("run-*.*"):
        path.unlink()
        removed += 1
    report = seed_demo_data(current_app.config)
    click.echo(f"Database reset, {removed} report file(s) removed. Demo data: {report.describe()}")


@click.command("import-suite")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@with_appcontext
def import_suite_command(path: Path) -> None:
    """Import a suite definition file (format: test_data/suites/*.json)."""
    try:
        report = import_suite_file(path)
    except SeedError as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(f"Imported {path.name}: {report.describe()}")


# --------------------------------------------------------------------------
# Server
# --------------------------------------------------------------------------


@click.command("serve")
@with_appcontext
def serve_command() -> None:
    """Start the web app with Waitress (bound to 127.0.0.1 by default)."""
    from waitress import serve

    app = current_app._get_current_object()  # type: ignore[attr-defined]
    host, port = app.config["HOST"], app.config["PORT"]
    if not _is_loopback(host) and not app.config["ALLOW_NON_LOCAL_BIND"]:
        raise click.ClickException(
            f"Refusing to bind to {host}: this tool has no authentication. Keep APITF_HOST=127.0.0.1 "
            "or set APITF_ALLOW_NON_LOCAL_BIND=true after reading the security section of the README."
        )
    if not _port_is_free(host, port):
        raise click.ClickException(
            f"Port {port} on {host} is already in use - is the app already running? "
            "Stop the other process or set APITF_PORT in .env."
        )
    interrupted = mark_interrupted_runs()
    if interrupted:
        click.echo(f"Marked {interrupted} run(s) interrupted by a previous shutdown as errors.")
    _print_banner(app)
    serve(app, host=host, port=port, threads=8, ident="api-testing-framework")
    click.echo("\nServer stopped. Goodbye!")


def _print_banner(app: Flask) -> None:
    base = f"http://{_browser_host(app.config['HOST'])}:{app.config['PORT']}"
    policy = TargetPolicy.from_config(app.config).describe()
    allowlist = ", ".join(policy["allowed_hosts"]) or "(empty - only the bundled mock API is reachable)"
    rows = [
        ("Dashboard", f"{base}/"),
        ("API docs", f"{base}/api/docs"),
        ("Health", f"{base}/api/v1/health"),
        ("Mock API", mock_api_base_url(app.config) if app.config["MOCK_API_ENABLED"] else "disabled"),
        ("Database", _display_path(_database_path())),
        ("Reports", _display_path(Path(app.config["REPORTS_DIR"]))),
        ("Allowlist", allowlist),
    ]
    click.echo()
    click.secho(f"  API Testing Framework v{_version()}", bold=True)
    click.echo("  " + "-" * 60)
    for label, value in rows:
        click.echo(f"  {label:<11} {value}")
    click.echo()
    click.secho(f"  Open {base}/ in your browser. Press Ctrl+C to stop.", fg="green")
    click.echo()


# --------------------------------------------------------------------------
# Running suites from the command line (through the REST API)
# --------------------------------------------------------------------------


@click.command("run-suite")
@click.argument("suite")
@click.option("--environment", "-e", help="Environment name (default: the suite's default environment).")
@with_appcontext
def run_suite_command(suite: str, environment: str | None) -> None:
    """Run SUITE (name or id) via the REST API. Exit code 0 only if every test passes."""
    with local_server(current_app._get_current_object()) as client:  # type: ignore[attr-defined]
        suite_id = client.find_id("suites", suite)
        payload: dict[str, Any] = {"suite_id": suite_id}
        if environment:
            payload["environment_id"] = client.find_id("environments", environment)
        run = client.call("POST", "/runs", json=payload)
    _print_run(run, show_results=True)
    raise SystemExit(0 if run["status"] == "passed" else 1)


@click.command("demo")
@with_appcontext
def demo_command() -> None:
    """Run every demo suite against the mock API and check each behaves as designed."""
    app = current_app._get_current_object()  # type: ignore[attr-defined]
    all_as_designed = True
    with local_server(app) as client:
        where = "a temporary local server" if client.temporary else "the running server"
        click.echo(f"Running the demo suites against the bundled mock API via {where} ({client.base_url})\n")
        click.echo(f"  {'Suite':<30} {'Status':<8} {'Pass':>4} {'Fail':>4} {'Err':>4} {'Time':>8}   Designed to")
        for name, expectation in DEMO_SUITES.items():
            try:
                suite_id = client.find_id("suites", name)
            except click.ClickException:
                click.secho(f"  {name:<30} missing - run ./run.sh reset to restore the demo data", fg="yellow")
                all_as_designed = False
                continue
            run = client.call("POST", "/runs", json={"suite_id": suite_id})
            ok = _matches_design(run, expectation)
            all_as_designed &= ok
            mark = click.style("as designed", fg="green") if ok else click.style("UNEXPECTED", fg="red", bold=True)
            status = click.style(f"{run['status'].upper():<8}", fg=_STATUS_COLORS.get(run["status"]))
            click.echo(
                f"  {name:<30} {status} {run['passed']:>4} {run['failed']:>4} {run['errors']:>4} "
                f"{_format_ms(run['duration_ms']):>8}   {_EXPECTATION_TEXT[expectation]:<12} {mark}"
            )
            for result in run["results"]:
                if result["status"] != "passed":
                    click.echo(f"      - {result['test_case_name']}: {_truncate(result['summary'], 110)}")
            click.echo(f"      report: {_display_path(_report_path(app, run['id'], 'html'))}")
    click.echo()
    if all_as_designed:
        click.secho("Demo finished: every suite behaved as designed.", fg="green", bold=True)
    else:
        click.secho("Demo finished with unexpected results (see above).", fg="red", bold=True)
    raise SystemExit(0 if all_as_designed else 1)


def _matches_design(run: dict[str, Any], expectation: str) -> bool:
    total = run["total"]
    return {
        "pass": run["status"] == "passed",
        "fail": total > 0 and run["failed"] == total,
        "error": total > 0 and run["errors"] == total,
    }[expectation]


def _print_run(run: dict[str, Any], show_results: bool) -> None:
    color = _STATUS_COLORS.get(run["status"])
    click.secho(
        f"Run #{run['id']} {run['target_name']}: {run['status'].upper()} - {run['passed']} passed, "
        f"{run['failed']} failed, {run['errors']} errors in {_format_ms(run['duration_ms'])}",
        fg=color,
        bold=True,
    )
    if show_results:
        for result in run["results"]:
            label = click.style(f"{result['status'].upper():<6}", fg=_STATUS_COLORS.get(result["status"]))
            click.echo(f"  {label} {result['test_case_name']}: {_truncate(result['summary'], 100)}")
    app = current_app._get_current_object()  # type: ignore[attr-defined]
    paths = [_display_path(_report_path(app, run["id"], fmt)) for fmt in ("json", "html")]
    click.echo(f"Reports: {', '.join(paths)}")


class ApiClient:
    """Minimal REST client used by the CLI commands."""

    def __init__(self, base_url: str, temporary: bool) -> None:
        self.base_url = base_url
        self.temporary = temporary
        self.session = requests.Session()
        self.session.trust_env = False  # never route local calls through a proxy

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self.session.request(method, f"{self.base_url}/api/v1{path}", timeout=(5, 900), **kwargs)
        except requests.RequestException as exc:
            raise click.ClickException(f"Could not reach the framework API: {exc}") from None
        if response.status_code >= 400:
            try:
                message = response.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = response.text[:200]
            raise click.ClickException(f"API error {response.status_code}: {message}")
        return response.json() if response.content else None

    def find_id(self, collection: str, name_or_id: str) -> int:
        if name_or_id.isdigit():
            return int(name_or_id)
        for item in self.call("GET", f"/{collection}")["items"]:
            if item["name"].lower() == name_or_id.lower():
                return item["id"]
        raise click.ClickException(f"No {collection[:-1]} named '{name_or_id}'")


@contextmanager
def local_server(app: Flask) -> Iterator[ApiClient]:
    """Use the already-running app if there is one, otherwise start a temporary server."""
    port = app.config["PORT"]
    base_url = f"http://{MOCK_API_HOST}:{port}"
    if _framework_is_running(base_url):
        yield ApiClient(base_url, temporary=False)
        return
    if not _port_is_free(MOCK_API_HOST, port):
        raise click.ClickException(f"Port {port} is used by another program; set APITF_PORT to a free port.")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # no per-request access log in CLI output
    logging.getLogger("app").setLevel(logging.WARNING)
    server = make_server(MOCK_API_HOST, port, app, threaded=True)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, name="apitf-temporary-server", daemon=True
    )
    thread.start()
    try:
        yield ApiClient(base_url, temporary=True)
    finally:
        server.shutdown()
        thread.join(timeout=5)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _framework_is_running(base_url: str) -> bool:
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(f"{base_url}/api/v1/health", timeout=2)
        return response.ok and response.json().get("service") == "api-testing-framework"
    except (requests.RequestException, ValueError):
        return False


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _browser_host(host: str) -> str:
    """Address to open in a browser. 0.0.0.0 (every interface, as used inside Docker)
    is not one, but a server bound to it is reachable through loopback."""
    return "127.0.0.1" if host == "0.0.0.0" else host


def _port_is_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _database_path() -> Path:
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    return Path(uri.removeprefix("sqlite:///")) if uri.startswith("sqlite:///") else Path(uri)


def _report_path(app: Flask, run_id: int, fmt: str) -> Path:
    return Path(app.config["REPORTS_DIR"]) / f"run-{run_id}.{fmt}"


def _display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _format_ms(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.0f} ms" if value < 1000 else f"{value / 1000:.2f} s"


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _version() -> str:
    from . import __version__

    return __version__
