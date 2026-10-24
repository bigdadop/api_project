"""Protections for the framework's own web interface.

The app has no user accounts (it is a local tool), so these controls defend
the operator's browser rather than authenticate users:

* **Host header allowlist** (Flask ``TRUSTED_HOSTS``) - blocks DNS-rebinding
  attacks where a malicious website points its domain at 127.0.0.1.
* **CSRF tokens** on every dashboard form - another website cannot make the
  operator's browser create tests or start runs.
* **Security headers** - a strict Content-Security-Policy (no inline scripts,
  no third-party origins), no framing, no MIME sniffing, no referrer.

The JSON API relies on requiring ``Content-Type: application/json``, which a
cross-site page cannot send without a CORS preflight that this API never
approves.
"""

from __future__ import annotations

import hmac
import secrets

from flask import Flask, Response, abort, request, session

CSRF_SESSION_KEY = "_csrf_token"
CSRF_FORM_FIELD = "csrf_token"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CSRF_EXEMPT_PREFIXES = ("/api/v1/", "/mock/api/")

DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
# Swagger UI injects inline styles, so its page gets a slightly relaxed policy.
API_DOCS_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def csrf_token() -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def init_web_security(app: Flask) -> None:
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def verify_csrf_token() -> None:
        if request.method not in _UNSAFE_METHODS or request.path.startswith(_CSRF_EXEMPT_PREFIXES):
            return
        expected = session.get(CSRF_SESSION_KEY, "")
        submitted = request.form.get(CSRF_FORM_FIELD) or request.headers.get("X-CSRF-Token", "")
        if not expected or not hmac.compare_digest(expected, submitted):
            abort(
                400,
                description="The form has expired or is invalid (CSRF check failed). Reload the page and try again.",
            )

    @app.after_request
    def set_security_headers(response: Response) -> Response:
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if response.mimetype == "text/html":
            headers.setdefault("Content-Security-Policy", DASHBOARD_CSP)
            headers.setdefault("Cache-Control", "no-store")
        return response
