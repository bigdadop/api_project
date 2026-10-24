"""Redaction of secrets, tokens and cookies.

Everything the framework logs, stores in SQLite or writes to a report passes
through a :class:`Redactor`. Two complementary strategies are used:

* **Key based** - values stored under sensitive names (``Authorization``,
  ``Set-Cookie``, ``password``, ``access_token``, ``X-API-Key`` ...) are
  replaced, whatever their content.
* **Value based** - every configured secret value (from ``APITF_SECRET_*``)
  is scrubbed wherever it appears, including URL-encoded and JSON-escaped
  forms, plus ``Bearer``/``Basic`` credentials found in free text.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import quote, quote_plus, unquote_plus, urlsplit, urlunsplit

REDACTED = "[REDACTED]"

# Secrets shorter than this are only redacted on exact matches; replacing
# very short substrings everywhere would corrupt unrelated text.
MIN_SUBSTRING_SECRET_LENGTH = 4

# A key is sensitive when one of its words *contains* one of these...
_SENSITIVE_FRAGMENTS = (
    "authorization",
    "cookie",
    "credential",
    "passphrase",
    "passwd",
    "password",
    "secret",
    "sessid",
    "sessionid",
    "token",
    "apikey",
)
# ...or *is* one of these...
_SENSITIVE_WORDS = frozenset({"session", "csrf", "xsrf", "jwt", "signature", "otp", "pwd"})
# ...or when two consecutive words form one of these pairs.
_SENSITIVE_PAIRS = frozenset(
    {("api", "key"), ("access", "key"), ("private", "key"), ("client", "key"), ("signing", "key")}
)
# Well-known keys that look sensitive but only describe a credential.
_SAFE_KEYS = frozenset({"token_type"})

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_AUTH_SCHEME = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_AUTH_HEADER_VALUE = re.compile(r"^\s*(Bearer|Basic|Digest|Token)\s+\S", re.IGNORECASE)
_QUERY_PAIR = re.compile(r"(?P<prefix>[?&;\s]|^)(?P<key>[A-Za-z0-9_.\-]{1,100})=(?P<value>[^&\s\"'#]+)")
_JSON_STRING_PAIR = re.compile(r'"(?P<key>[^"\\]{1,100})"(?P<sep>\s*:\s*)"(?P<value>(?:[^"\\]|\\.)*)"')


def _key_words(key: str) -> list[str]:
    key = _CAMEL_BOUNDARY.sub("_", key).lower()
    return [word for word in _NON_WORD.split(key) if word]


def is_sensitive_key(key: str, extra_keys: Iterable[str] = ()) -> bool:
    """Return True when ``key`` (a header, JSON key or query name) names a secret."""
    words = _key_words(str(key))
    normalized = "_".join(words)
    if normalized in _SAFE_KEYS:
        return False
    if normalized in {"_".join(_key_words(extra)) for extra in extra_keys}:
        return True
    if any(fragment in word for word in words for fragment in _SENSITIVE_FRAGMENTS):
        return True
    if any(word in _SENSITIVE_WORDS for word in words):
        return True
    return any(pair in _SENSITIVE_PAIRS for pair in zip(words, words[1:], strict=False))


class Redactor:
    """Scrubs known secret values and sensitive fields from data."""

    def __init__(self, secret_values: Iterable[str] = (), extra_keys: Iterable[str] = ()) -> None:
        self._extra_keys = tuple(extra_keys)
        self._exact_secrets = frozenset(value for value in secret_values if value)
        variants: set[str] = set()
        for value in self._exact_secrets:
            if len(value) < MIN_SUBSTRING_SECRET_LENGTH:
                continue
            variants.update({value, quote(value, safe=""), quote_plus(value), json.dumps(value)[1:-1]})
        # Longest first so a secret containing another secret is fully replaced.
        self._substring_secrets = sorted(variants, key=len, reverse=True)

    def is_sensitive_key(self, key: str) -> bool:
        return is_sensitive_key(key, self._extra_keys)

    # -- strings -------------------------------------------------------------

    def text(self, value: str) -> str:
        """Redact secrets, credentials and sensitive ``key=value`` pairs in free text."""
        if not value:
            return value
        if value in self._exact_secrets:
            return REDACTED
        for secret in self._substring_secrets:
            if secret in value:
                value = value.replace(secret, REDACTED)
        value = _AUTH_SCHEME.sub(lambda m: f"{m.group(1)} {REDACTED}", value)
        value = _QUERY_PAIR.sub(self._redact_query_match, value)
        return _JSON_STRING_PAIR.sub(self._redact_json_pair_match, value)

    def _redact_query_match(self, match: re.Match[str]) -> str:
        if self.is_sensitive_key(match.group("key")):
            return f"{match.group('prefix')}{match.group('key')}={REDACTED}"
        return match.group(0)

    def _redact_json_pair_match(self, match: re.Match[str]) -> str:
        if self.is_sensitive_key(match.group("key")):
            return f'"{match.group("key")}"{match.group("sep")}"{REDACTED}"'
        return match.group(0)

    def url(self, url: str) -> str:
        """Redact credentials, sensitive query parameters and secret values in a URL."""
        try:
            parts = urlsplit(url)
        except ValueError:
            return self.text(url)
        netloc = parts.netloc
        if "@" in netloc:
            netloc = f"{REDACTED}@{netloc.rpartition('@')[2]}"
        query = "&".join(self._redact_query_part(part) for part in parts.query.split("&")) if parts.query else ""
        return self.text(urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment)))

    def _redact_query_part(self, part: str) -> str:
        key, sep, _value = part.partition("=")
        if sep and self.is_sensitive_key(unquote_plus(key)):
            return f"{key}={REDACTED}"
        return part

    # -- structures ----------------------------------------------------------

    def header_value(self, name: str, value: str) -> str:
        if self.is_sensitive_key(name):
            scheme = _AUTH_HEADER_VALUE.match(value or "")
            return f"{scheme.group(1)} {REDACTED}" if scheme else REDACTED
        return self.text(value)

    def headers(self, headers: Mapping[str, str] | Iterable[tuple[str, str]]) -> Any:
        """Redact a header mapping or a list of ``(name, value)`` pairs (same shape out)."""
        if isinstance(headers, Mapping):
            return {name: self.header_value(name, str(value)) for name, value in headers.items()}
        return [(name, self.header_value(name, str(value))) for name, value in headers]

    def json(self, data: Any) -> Any:
        """Recursively redact a JSON-compatible value."""
        if isinstance(data, Mapping):
            return {
                key: REDACTED if self._should_mask(str(key), value) else self.json(value) for key, value in data.items()
            }
        if isinstance(data, (list, tuple)):
            return [self.json(item) for item in data]
        if isinstance(data, str):
            return self.text(data)
        return data

    def _should_mask(self, key: str, value: Any) -> bool:
        # Booleans and nulls carry no secret ("password_required": true).
        return self.is_sensitive_key(key) and value is not None and not isinstance(value, bool)


class RedactingLogFilter(logging.Filter):
    """Logging filter that scrubs every record before it is emitted."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = self.redactor.text(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True
