"""Server-rendered dashboard (Jinja templates, local CSS/JS, no build step)."""

from __future__ import annotations

from flask import Blueprint

dashboard_bp = Blueprint("dashboard", __name__)

# Import view modules so they register their routes on the blueprint.
from . import ai, environments, overview, quick_test, runs, settings, suites, test_cases  # noqa: E402,F401
