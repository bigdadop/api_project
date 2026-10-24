"""Versioned REST API (``/api/v1``)."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, jsonify, request

from ...errors import AppError

api_bp = Blueprint("api", __name__, url_prefix="/api/v1")


def json_payload() -> Any:
    """Parsed JSON request body; enforces ``Content-Type: application/json``.

    Requiring JSON also protects the API against cross-site form submissions:
    browsers cannot send a cross-origin JSON request without a CORS preflight,
    and this API does not answer preflights.
    """
    if not request.is_json:
        raise AppError("Content-Type must be application/json", code="UNSUPPORTED_MEDIA_TYPE", status_code=415)
    data = request.get_json(silent=True)
    if data is None:
        raise AppError("Request body is not valid JSON", code="INVALID_JSON", status_code=400)
    return data


def int_arg(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise AppError(f"Query parameter '{name}' must be an integer", code="INVALID_QUERY") from None
    if not minimum <= value <= maximum:
        raise AppError(f"Query parameter '{name}' must be between {minimum} and {maximum}", code="INVALID_QUERY")
    return value


def created(body: dict[str, Any], location: str):
    return jsonify(body), 201, {"Location": location}


# Import route modules so they register themselves on the blueprint.
from . import docs, environments, health, reports, runs, suites, test_cases  # noqa: E402,F401
