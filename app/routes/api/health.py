"""Health check."""

from __future__ import annotations

from flask import current_app, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ... import __version__
from ...extensions import db
from ...models import isoformat, utcnow
from . import api_bp


@api_bp.get("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
        database = "ok"
    except SQLAlchemyError:
        database = "unavailable"
    healthy = database == "ok"
    body = {
        "status": "ok" if healthy else "degraded",
        "service": "api-testing-framework",
        "version": __version__,
        "database": database,
        "mock_api_enabled": bool(current_app.config["MOCK_API_ENABLED"]),
        "time": isoformat(utcnow()),
    }
    return jsonify(body), 200 if healthy else 503
