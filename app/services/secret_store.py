"""Resolve environment secret references from process environment variables.

Secrets are never stored in the database. An environment only stores a
reference such as ``{"api_token": "APITF_SECRET_MOCK_TOKEN"}`` and the value is
read from the process environment (typically loaded from ``.env``) at the
moment a test runs.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

from ..config import SECRET_ENV_PREFIX

SECRET_REF_PATTERN = re.compile(rf"^{SECRET_ENV_PREFIX}[A-Z0-9_]{{1,64}}$")


def is_valid_secret_ref(ref: str) -> bool:
    return bool(SECRET_REF_PATTERN.match(ref))


def lookup_secrets(secret_refs: Mapping[str, str], environ: Mapping[str, str] | None = None) -> dict[str, str | None]:
    """Return ``{variable_name: value}``; the value is ``None`` when not configured.

    Invalid references (wrong prefix) resolve to ``None`` as well, so a stored
    definition can never read an arbitrary process variable.
    """
    environ = os.environ if environ is None else environ
    values: dict[str, str | None] = {}
    for name, ref in secret_refs.items():
        value = environ.get(ref) if is_valid_secret_ref(ref) else None
        values[name] = value if value else None
    return values


def secret_status(secret_refs: Mapping[str, str], environ: Mapping[str, str] | None = None) -> dict[str, bool]:
    """Whether each referenced secret is configured, without revealing values."""
    return {name: value is not None for name, value in lookup_secrets(secret_refs, environ).items()}


def known_secret_values(environ: Mapping[str, str] | None = None) -> list[str]:
    """All configured secret values, used to scrub logs and reports."""
    environ = os.environ if environ is None else environ
    return [value for key, value in environ.items() if key.startswith(SECRET_ENV_PREFIX) and value]
