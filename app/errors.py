"""Application errors and the consistent JSON error format.

Every API error response has the shape::

    {"error": {"code": "INVALID_TEST_CASE", "message": "...", "details": [...]}}

``details`` is only present for validation errors and lists
``{"field": ..., "message": ...}`` entries.
"""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask, jsonify, render_template, request
from flask.globals import request_ctx
from werkzeug.exceptions import HTTPException

logger = logging.getLogger(__name__)

JSON_PATH_PREFIXES = ("/api/v1/", "/mock/api/")

_HTTP_ERROR_CODES = {
    400: "BAD_REQUEST",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    429: "TOO_MANY_REQUESTS",
}


class AppError(Exception):
    status_code = 400
    code = "BAD_REQUEST"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.details = details or []

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"error": error}


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"


def error_response(code: str, message: str, status: int, details: list[dict[str, str]] | None = None):
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return jsonify(body), status


def wants_json() -> bool:
    return request.path.startswith(JSON_PATH_PREFIXES)


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(AppError)
    def handle_app_error(error: AppError):
        if wants_json():
            return jsonify(error.to_dict()), error.status_code
        return _error_page(error.status_code, error.message)

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        status = error.code or 500
        if wants_json():
            code = _HTTP_ERROR_CODES.get(status, "HTTP_ERROR")
            return error_response(code, error.description or error.name, status)
        return _error_page(status, error.description or error.name)

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        logger.exception("Unhandled error while processing %s %s", request.method, request.path)
        message = "An unexpected internal error occurred. Check the server logs for details."
        if wants_json():
            return error_response("INTERNAL_ERROR", message, 500)
        return _error_page(500, message)


def _error_page(status: int, message: str):
    titles = {400: "Bad request", 404: "Page not found", 405: "Method not allowed", 500: "Something went wrong"}
    # A request rejected before routing (e.g. an untrusted Host header) has no URL
    # adapter, so templates that call url_for() would crash; use the standalone page.
    template = "errors/error.html" if request_ctx.url_adapter is not None else "errors/bare_error.html"
    return render_template(template, status=status, title=titles.get(status, "Error"), message=message), status
