"""Turn a pasted cURL command into the fields of a test request.

Only the request is imported (method, URL, headers, body, basic auth, redirect
flag); nothing is executed. Parsing uses ``shlex`` (POSIX shell quoting), the
format browsers produce with "Copy as cURL" and most API docs use. Options that
do not change the request (``-s``, ``-v``, ``--compressed``...) are ignored, and
unknown options are reported back instead of being silently dropped.
"""

from __future__ import annotations

import base64
import re
import shlex
from dataclasses import dataclass, field
from urllib.parse import parse_qsl

CURL_PREFIX = re.compile(r"^\s*curl(\.exe)?\s", re.IGNORECASE)

_VALUE_OPTIONS = {
    "-X": "method",
    "--request": "method",
    "-H": "header",
    "--header": "header",
    "-d": "data",
    "--data": "data",
    "--data-raw": "data",
    "--data-binary": "data",
    "--data-ascii": "data",
    "--data-urlencode": "data",
    "--json": "json",
    "-u": "user",
    "--user": "user",
    "-b": "cookie",
    "--cookie": "cookie",
    "-A": "user_agent",
    "--user-agent": "user_agent",
    "-e": "referer",
    "--referer": "referer",
    "--url": "url",
    "-m": "max_time",
    "--max-time": "max_time",
}
_FLAG_OPTIONS = {"-G": "get", "--get": "get", "-L": "location", "--location": "location"}
_IGNORED_FLAGS = {
    "-s", "--silent", "-S", "--show-error", "-v", "--verbose", "-i", "--include", "--compressed",
    "-f", "--fail", "-#", "--progress-bar", "-N", "--no-buffer", "-g", "--globoff", "-k", "--insecure",
}  # fmt: skip
_IGNORED_WITH_VALUE = {"-o", "--output", "-w", "--write-out", "--connect-timeout", "--retry"}


class CurlImportError(ValueError):
    """The text is not a cURL command this importer understands."""


@dataclass
class CurlRequest:
    method: str = "GET"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, str | list[str]] = field(default_factory=dict)
    body: str | None = None
    basic_user: str | None = None
    basic_password: str | None = None
    follow_redirects: bool = False
    timeout_seconds: float | None = None
    warnings: list[str] = field(default_factory=list)


def looks_like_curl(text: str) -> bool:
    return bool(CURL_PREFIX.match(text or ""))


def parse_curl(text: str) -> CurlRequest:
    # Join shell line continuations (backslash at the end of a line).
    joined = re.sub(r"\\\r?\n", " ", text.strip())
    try:
        tokens = shlex.split(joined)
    except ValueError as exc:
        raise CurlImportError(f"Could not read the cURL command: {exc}") from None
    if not tokens or tokens[0].lower() not in ("curl", "curl.exe"):
        raise CurlImportError("The text does not start with 'curl'")

    request = CurlRequest()
    explicit_method: str | None = None
    data_parts: list[str] = []
    send_as_query = False
    index = 1
    while index < len(tokens):
        token = tokens[index]
        name, value = token, None
        if token.startswith("--") and "=" in token:
            name, value = token.split("=", 1)
        elif len(token) > 2 and token[0] == "-" and token[1] != "-" and token[:2] in _VALUE_OPTIONS:
            name, value = token[:2], token[2:]  # -XPOST, -H'Accept: x'

        if name in _VALUE_OPTIONS:
            if value is None:
                index += 1
                if index >= len(tokens):
                    raise CurlImportError(f"Option {name} needs a value")
                value = tokens[index]
            kind = _VALUE_OPTIONS[name]
            if kind == "method":
                explicit_method = value.upper()
            elif kind == "header":
                header, sep, header_value = value.partition(":")
                if not sep or not header.strip():
                    request.warnings.append(f"Skipped a header without a name: {value!r}")
                else:
                    request.headers[header.strip()] = header_value.strip()
            elif kind == "data":
                data_parts.append(value)
            elif kind == "json":
                data_parts.append(value)
                request.headers.setdefault("Content-Type", "application/json")
                request.headers.setdefault("Accept", "application/json")
            elif kind == "user":
                user, _, password = value.partition(":")
                request.basic_user, request.basic_password = user, password
            elif kind == "cookie":
                request.headers["Cookie"] = value
            elif kind == "user_agent":
                request.headers["User-Agent"] = value
            elif kind == "referer":
                request.headers["Referer"] = value
            elif kind == "url":
                request.url = value
            elif kind == "max_time":
                try:
                    request.timeout_seconds = float(value)
                except ValueError:
                    request.warnings.append(f"Ignored --max-time {value!r} (not a number)")
        elif name in _FLAG_OPTIONS:
            if _FLAG_OPTIONS[name] == "get":
                send_as_query = True
            else:
                request.follow_redirects = True
        elif name in _IGNORED_FLAGS:
            if name in ("-k", "--insecure"):
                request.warnings.append("Ignored -k/--insecure: certificates are always verified")
        elif name in _IGNORED_WITH_VALUE:
            index += 1
        elif token.startswith("-") and token != "-":
            request.warnings.append(f"Ignored unsupported option {token}")
        elif not request.url:
            request.url = token
        else:
            request.warnings.append(f"Ignored extra argument {token!r}")
        index += 1

    if not request.url:
        raise CurlImportError("The cURL command has no URL")
    if not re.match(r"^https?://", request.url, re.IGNORECASE):
        request.url = "http://" + request.url  # curl's own default

    body = "&".join(data_parts) if data_parts else None
    if send_as_query and body is not None:
        for key, item in parse_qsl(body, keep_blank_values=True):
            existing = request.query_params.get(key)
            if existing is None:
                request.query_params[key] = item
            else:
                request.query_params[key] = [*existing, item] if isinstance(existing, list) else [existing, item]
        body = None
    request.body = body
    request.method = explicit_method or ("POST" if body is not None else "GET")

    # An Authorization: Basic header is turned into the one-time username/password fields.
    auth = next((key for key in request.headers if key.lower() == "authorization"), None)
    if auth and request.basic_user is None and request.headers[auth].lower().startswith("basic "):
        try:
            decoded = base64.b64decode(request.headers[auth][6:].strip(), validate=True).decode()
            request.basic_user, _, request.basic_password = decoded.partition(":")
            del request.headers[auth]
        except (ValueError, UnicodeDecodeError):
            pass
    return request
