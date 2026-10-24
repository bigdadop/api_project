"""Report endpoints: machine-readable JSON and human-readable HTML."""

from __future__ import annotations

from flask import Response, request

from ...services import history
from ...services.reports import report_content
from . import api_bp

# The HTML report contains data captured from third-party APIs. It ships no
# scripts and this policy forbids running any, even if escaping ever failed.
HTML_REPORT_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _report_response(run_id: int, fmt: str, mimetype: str) -> Response:
    run = history.get_run(run_id)
    response = Response(report_content(run, fmt), mimetype=mimetype)
    if request.args.get("download") in ("1", "true"):
        response.headers["Content-Disposition"] = f'attachment; filename="run-{run_id}.{fmt}"'
    return response


@api_bp.get("/reports/<int:run_id>.json")
def json_report(run_id: int):
    return _report_response(run_id, "json", "application/json")


@api_bp.get("/reports/<int:run_id>.html")
def html_report(run_id: int):
    response = _report_response(run_id, "html", "text/html")
    response.headers["Content-Security-Policy"] = HTML_REPORT_CSP
    return response
