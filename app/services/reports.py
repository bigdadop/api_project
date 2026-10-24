"""JSON and HTML run reports.

Reports are built from the database (the source of truth) and written to the
reports directory when a run finishes:

* ``run-<id>.json`` - stable, machine-readable format for CI and scripts;
* ``run-<id>.html`` - self-contained page (inline CSS, no JavaScript, no
  external assets) that can be opened offline or attached to a ticket.

All data in a report has already been redacted before it was stored.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flask import current_app

from ..models import isoformat, utcnow

if TYPE_CHECKING:
    from ..models import TestRun

REPORT_FORMAT = "apitf-run-report"
REPORT_VERSION = "1.0"


def build_report(run: TestRun) -> dict[str, Any]:
    from .. import __version__

    return {
        "report_format": REPORT_FORMAT,
        "report_version": REPORT_VERSION,
        "generated_at": isoformat(utcnow()),
        "generator": {"name": "API Testing Framework", "version": __version__},
        "run": run.summary_dict(),
        "summary": {
            "status": run.status,
            "total": run.total,
            "passed": run.passed,
            "failed": run.failed,
            "errors": run.errors,
            "pass_rate": run.pass_rate,
            "duration_ms": run.duration_ms,
        },
        "results": [result.to_dict() for result in run.results],
    }


def render_html_report(run: TestRun, report: dict[str, Any] | None = None) -> str:
    template = current_app.jinja_env.get_template("reports/run_report.html")
    return template.render(run=run, report=report or build_report(run))


def report_path(run_id: int, fmt: str) -> Path:
    return Path(current_app.config["REPORTS_DIR"]) / f"run-{run_id}.{fmt}"


def write_reports(run: TestRun) -> tuple[Path, Path]:
    """Write both report files for a finished run and return their paths."""
    report = build_report(run)
    json_path, html_path = report_path(run.id, "json"), report_path(run.id, "html")
    _atomic_write(json_path, json.dumps(report, indent=2, ensure_ascii=False))
    _atomic_write(html_path, render_html_report(run, report))
    return json_path, html_path


def report_content(run: TestRun, fmt: str) -> str:
    """Report text for a run: the stored file, (re)generated when missing."""
    if run.status == "running":  # partial report of an in-progress run; never cached
        report = build_report(run)
        return json.dumps(report, indent=2, ensure_ascii=False) if fmt == "json" else render_html_report(run, report)
    path = report_path(run.id, fmt)
    if not path.exists():
        write_reports(run)
    return path.read_text(encoding="utf-8")


def _atomic_write(path: Path, content: str) -> None:
    """Write via a temporary file and rename, so readers never see half a report."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
