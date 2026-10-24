"""Overview page and the API documentation page."""

from __future__ import annotations

from flask import current_app, make_response, render_template

from ...config import mock_api_base_url
from ...services import history
from ...services import test_management as service
from ...services.secret_store import secret_status
from ...services.target_policy import TargetPolicy
from ...web_security import API_DOCS_CSP
from . import dashboard_bp


@dashboard_bp.get("/")
def overview():
    config = current_app.config
    environments = service.list_environments()
    missing_secrets = sorted(
        {
            f"{env.name}: {name}"
            for env in environments
            for name, ok in secret_status(env.secret_refs or {}).items()
            if not ok
        }
    )
    return render_template(
        "overview.html",
        stats=history.dashboard_stats(),
        recent_runs=history.query_runs(limit=8).items,
        suites=service.list_suites(),
        environments=environments,
        policy=TargetPolicy.from_config(config).describe(),
        limits={
            "max_response_bytes": config["MAX_RESPONSE_BYTES"],
            "max_redirects": config["MAX_REDIRECTS"],
            "max_timeout_seconds": config["MAX_TIMEOUT_SECONDS"],
        },
        mock_url=mock_api_base_url(config) if config["MOCK_API_ENABLED"] else None,
        missing_secrets=missing_secrets,
    )


@dashboard_bp.get("/api/docs")
def api_docs():
    response = make_response(render_template("api_docs.html"))
    response.headers["Content-Security-Policy"] = API_DOCS_CSP
    return response
