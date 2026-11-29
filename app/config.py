"""Application configuration.

Every setting can be overridden with an ``APITF_*`` environment variable
(see ``.env.example``). ``build_config`` reads from a mapping instead of
``os.environ`` directly so the configuration logic is easy to unit test.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5050

# Prefix that every secret reference must use. Environments can only read
# secrets from variables with this prefix, so a test definition can never
# exfiltrate unrelated process variables such as cloud credentials.
SECRET_ENV_PREFIX = "APITF_SECRET_"

# Path under which the bundled mock API is mounted (see app/mock_api.py).
MOCK_API_PREFIX = "/mock/api"

# The mock API is always addressed through IPv4 loopback. This is the only
# loopback destination the outbound request policy will ever allow.
MOCK_API_HOST = "127.0.0.1"


class ConfigError(ValueError):
    """Raised when an environment variable holds an invalid value."""


def _get(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    value = _get(environ, name)
    if value is None:
        return default
    lowered = value.lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false, got {value!r}")


def _number(
    environ: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
    cast: type = int,
) -> Any:
    value = _get(environ, name)
    if value is None:
        return default
    try:
        number = cast(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc
    if not minimum <= number <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {number}")
    return number


def _list(environ: Mapping[str, str], name: str, default: list[str]) -> list[str]:
    value = _get(environ, name)
    if value is None:
        return list(default)
    return [item.strip() for item in value.split(",") if item.strip()]


def build_config(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return the Flask configuration dictionary built from ``environ``."""
    environ = os.environ if environ is None else environ

    instance_dir = PROJECT_ROOT / "instance"
    database_url = _get(environ, "APITF_DATABASE_URL") or f"sqlite:///{instance_dir / 'apitf.sqlite3'}"
    reports_dir = Path(_get(environ, "APITF_REPORTS_DIR") or PROJECT_ROOT / "reports")

    return {
        # Flask / Flask-SQLAlchemy
        # A random key is generated per process when none is configured; it only
        # protects the dashboard session cookie that carries the CSRF token.
        "SECRET_KEY": _get(environ, "APITF_SECRET_KEY") or secrets.token_hex(32),
        "SQLALCHEMY_DATABASE_URI": database_url,
        "SQLALCHEMY_ENGINE_OPTIONS": {"connect_args": {"timeout": 15}} if database_url.startswith("sqlite") else {},
        "MAX_CONTENT_LENGTH": 1024 * 1024,  # largest accepted request body (1 MiB)
        "TRUSTED_HOSTS": _list(environ, "APITF_TRUSTED_HOSTS", ["127.0.0.1", "localhost"]),
        "SESSION_COOKIE_SAMESITE": "Strict",
        "SESSION_COOKIE_HTTPONLY": True,
        # Server binding
        "HOST": _get(environ, "APITF_HOST") or DEFAULT_HOST,
        "PORT": _number(environ, "APITF_PORT", DEFAULT_PORT, minimum=1, maximum=65535),
        "ALLOW_NON_LOCAL_BIND": _bool(environ, "APITF_ALLOW_NON_LOCAL_BIND", False),
        # Storage
        "INSTANCE_DIR": instance_dir,
        "REPORTS_DIR": reports_dir,
        # Outbound request policy (see app/services/target_policy.py)
        "MOCK_API_ENABLED": _bool(environ, "APITF_MOCK_API_ENABLED", True),
        "ALLOWED_TARGET_HOSTS": _list(environ, "APITF_ALLOWED_TARGET_HOSTS", []),
        "MAX_RESPONSE_BYTES": _number(
            environ, "APITF_MAX_RESPONSE_BYTES", 1024 * 1024, minimum=1024, maximum=50 * 1024 * 1024
        ),
        "MAX_REDIRECTS": _number(environ, "APITF_MAX_REDIRECTS", 5, minimum=0, maximum=10),
        "DEFAULT_TIMEOUT_SECONDS": _number(
            environ, "APITF_DEFAULT_TIMEOUT_SECONDS", 10.0, minimum=0.1, maximum=120, cast=float
        ),
        "MAX_TIMEOUT_SECONDS": _number(
            environ, "APITF_MAX_TIMEOUT_SECONDS", 30.0, minimum=0.1, maximum=120, cast=float
        ),
        # Reporting / logging
        "STORED_BODY_LIMIT": 64 * 1024,  # characters of each response body kept in history
        "EXTRA_REDACT_KEYS": _list(environ, "APITF_REDACT_KEYS", []),
        "LOG_LEVEL": (_get(environ, "APITF_LOG_LEVEL") or "INFO").upper(),
        # Optional AI assistant (a local model served by Ollama; see app/services/ai_assistant.py)
        "AI_ENABLED": _bool(environ, "APITF_AI_ENABLED", False),
        "AI_BASE_URL": _ai_base_url(environ),
        "AI_MODEL": _get(environ, "APITF_AI_MODEL") or "qwen3.5:4b",
        "AI_TIMEOUT_SECONDS": _number(environ, "APITF_AI_TIMEOUT_SECONDS", 120.0, minimum=5, maximum=600, cast=float),
    }


def _ai_base_url(environ: Mapping[str, str]) -> str:
    """Where Ollama listens. Only the operator sets this (never a test), and only http(s)."""
    url = (_get(environ, "APITF_AI_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
    if not url.startswith(("http://", "https://")) or "@" in url.split("//", 1)[1].split("/", 1)[0]:
        raise ConfigError(f"APITF_AI_BASE_URL must be an http(s) URL without credentials, got {url!r}")
    return url


def mock_api_base_url(config: Mapping[str, Any]) -> str:
    """Base URL of the bundled mock API for the configured port."""
    return f"http://{MOCK_API_HOST}:{config['PORT']}{MOCK_API_PREFIX}"
