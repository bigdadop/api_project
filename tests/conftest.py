"""Shared fixtures for the framework's own test suite.

The tests are hermetic: they never use the public internet, ignore any
``APITF_*`` settings from the developer's shell, use a temporary SQLite file
per test and serve the bundled mock API on an ephemeral local port.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from flask import Flask
from werkzeug.serving import make_server

from app import create_app
from app.extensions import db
from tests.helpers import CSRF_TOKEN, MOCK_PASSWORD, MOCK_TOKEN

# Ignore any local configuration so results never depend on the developer's shell.
for _key in [key for key in os.environ if key.startswith("APITF_")]:
    del os.environ[_key]


logging.getLogger("werkzeug").setLevel(logging.ERROR)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Flask]:
    monkeypatch.setenv("APITF_SECRET_MOCK_TOKEN", MOCK_TOKEN)
    monkeypatch.setenv("APITF_SECRET_MOCK_PASSWORD", MOCK_PASSWORD)
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.sqlite3'}",
            "REPORTS_DIR": tmp_path / "reports",
            "ALLOWED_TARGET_HOSTS": [],
            "MOCK_API_ENABLED": True,
            "PORT": 5050,
        }
    )
    yield application
    with application.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def client(app: Flask):
    return app.test_client()


@pytest.fixture
def live_server(app: Flask) -> Iterator[str]:
    """Serve the app on a real socket so the executor can call the mock API.

    The policy's mock-API exception follows ``app.config["PORT"]``, which is set
    to the ephemeral port chosen by the OS.
    """
    server = make_server("127.0.0.1", 0, app, threaded=True)
    app.config["PORT"] = server.server_port
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture
def mock_url(live_server: str) -> str:
    return f"{live_server}/mock/api"


@pytest.fixture
def seeded(app: Flask, live_server: str) -> str:
    """Live server plus the demo environments, test cases and suites."""
    from app.services.seed import seed_demo_data

    with app.app_context():
        seed_demo_data(app.config)
    return live_server


@pytest.fixture
def csrf_client(app: Flask):
    """Test client whose session already holds a known CSRF token."""
    test_client = app.test_client()
    with test_client.session_transaction() as session:
        session["_csrf_token"] = CSRF_TOKEN
    return test_client
