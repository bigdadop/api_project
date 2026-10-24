"""Jinja filters and globals shared by the dashboard and the HTML report."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from flask import Flask


def format_datetime(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S UTC") if value else "-"


def format_ms(value: float | None) -> str:
    if value is None:
        return "-"
    if value < 1000:
        return f"{value:.0f} ms"
    return f"{value / 1000:.2f} s"


def pretty_json(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def compact_json(value: Any, limit: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def register_template_helpers(app: Flask) -> None:
    from . import __version__

    app.add_template_filter(format_datetime, "dt")
    app.add_template_filter(format_ms, "ms")
    app.add_template_filter(pretty_json, "pretty")
    app.add_template_filter(compact_json, "compact")
    app.add_template_global(__version__, "app_version")
