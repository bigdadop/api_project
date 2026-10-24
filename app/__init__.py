"""Automated API Testing Framework - Flask application factory.

``flask --app app <command>`` discovers :func:`create_app` automatically;
``./run.sh`` wraps those commands inside the project's Conda environment.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from flask import Flask

__version__ = "1.0.0"


def create_app(overrides: Mapping[str, Any] | None = None) -> Flask:
    # Imports are local so that modules can import ``__version__`` without cycles.
    from .cli import register_cli
    from .config import build_config
    from .errors import register_error_handlers
    from .extensions import db
    from .logging_config import configure_logging
    from .mock_api import mock_bp
    from .routes.api import api_bp
    from .routes.dashboard import dashboard_bp
    from .templating import register_template_helpers
    from .web_security import init_web_security

    app = Flask(__name__)
    app.config.update(build_config())
    if overrides:
        app.config.update(overrides)
    app.json.sort_keys = False  # keep fields in declaration order

    _prepare_storage(app)
    db.init_app(app)
    configure_logging(app)
    init_web_security(app)
    register_error_handlers(app)
    register_template_helpers(app)

    app.register_blueprint(api_bp)
    app.register_blueprint(dashboard_bp)
    if app.config["MOCK_API_ENABLED"]:
        app.register_blueprint(mock_bp)
    register_cli(app)

    with app.app_context():
        from . import models  # noqa: F401  - make sure every table is registered

        db.create_all()  # idempotent: only creates missing tables
    return app


def _prepare_storage(app: Flask) -> None:
    Path(app.config["REPORTS_DIR"]).mkdir(parents=True, exist_ok=True)
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if uri.startswith("sqlite:///") and uri != "sqlite:///:memory:":
        Path(uri.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
