"""Logging setup with secret redaction applied to every emitted record."""

from __future__ import annotations

import logging

from flask import Flask

from .services.redaction import RedactingLogFilter, Redactor
from .services.secret_store import known_secret_values

_HANDLER_MARKER = "_apitf_handler"


def configure_logging(app: Flask) -> None:
    """Attach one redacting stderr handler to the root logger (once per process)."""
    if app.testing:
        return
    root = logging.getLogger()
    if any(getattr(handler, _HANDLER_MARKER, False) for handler in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    redactor = Redactor([*known_secret_values(), app.config["SECRET_KEY"]], app.config["EXTRA_REDACT_KEYS"])
    handler.addFilter(RedactingLogFilter(redactor))
    setattr(handler, _HANDLER_MARKER, True)
    root.addHandler(handler)
    root.setLevel(app.config["LOG_LEVEL"])
    # Library chatter that could include full URLs stays at WARNING.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
