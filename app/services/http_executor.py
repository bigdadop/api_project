"""Request executor: sends one HTTP request under the outbound request policy.

The executor only *captures* what happened (status, headers, body, timing,
redirect chain). Deciding whether a test passed is the job of
``app/services/validators.py``, which never performs I/O.

Safety controls applied here:

* every URL - including each redirect hop - is checked by ``TargetPolicy``;
* the IP address of every new socket is re-checked before any bytes are sent
  (``GuardedHTTPAdapter``), so DNS rebinding cannot bypass the policy;
* a total deadline covers connecting, redirects and reading the body;
* response bodies are streamed and aborted once they exceed the size limit;
* proxies, ``.netrc`` credentials and other environment settings are ignored;
* sensitive headers are dropped when a redirect leaves the original origin;
* no automatic retries, so a POST is never sent twice.
"""

from __future__ import annotations

import codecs
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from requests.models import PreparedRequest
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ReadTimeoutError

from .redaction import is_sensitive_key
from .target_policy import CheckedTarget, TargetPolicy, TargetPolicyError

ALLOWED_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
USER_AGENT = "APITestingFramework/1.0"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
CHUNK_SIZE = 64 * 1024
MAX_JSON_DEPTH = 64

_CHARSET = re.compile(r"charset=[\"']?([A-Za-z0-9._\-]+)", re.IGNORECASE)
_TEXTUAL_TYPES = ("json", "xml", "javascript", "x-www-form-urlencoded", "yaml", "csv", "html")


class ExecutionError(Exception):
    """The request could not be completed (blocked, timed out, refused, too large...)."""

    def __init__(self, code: str, message: str, *, blocked: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        # Set when a destination still needs the user's permission: {"host", "port", "url", "after_redirects"}.
        self.blocked = blocked


@dataclass(frozen=True)
class ExecutionLimits:
    max_response_bytes: int = 1024 * 1024
    max_redirects: int = 5
    max_timeout_seconds: float = 30.0

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> ExecutionLimits:
        return cls(
            max_response_bytes=int(config["MAX_RESPONSE_BYTES"]),
            max_redirects=int(config["MAX_REDIRECTS"]),
            max_timeout_seconds=float(config["MAX_TIMEOUT_SECONDS"]),
        )


@dataclass
class HttpRequestSpec:
    """A fully resolved request (environment placeholders already substituted)."""

    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, Any] = field(default_factory=dict)
    body: Any = None
    timeout_seconds: float = 10.0
    follow_redirects: bool = False

    def full_url(self) -> str:
        """The URL with query parameters applied, normalized the way it will be sent."""
        prepared = PreparedRequest()
        try:
            prepared.prepare_url(self.url, _encode_params(self.query_params))
        except requests.exceptions.RequestException:
            raise ExecutionError("INVALID_URL", "URL is not a valid absolute http:// or https:// URL") from None
        return prepared.url

    def encoded_body(self) -> tuple[bytes | None, str | None]:
        """Body bytes and the Content-Type to use when none is set explicitly."""
        if self.body is None:
            return None, None
        if isinstance(self.body, str):
            return self.body.encode("utf-8"), "text/plain; charset=utf-8"
        return json.dumps(self.body, ensure_ascii=False).encode("utf-8"), "application/json"


@dataclass
class RedirectHop:
    status_code: int
    url: str
    location: str


@dataclass
class HttpResponse:
    """Everything captured about a response, independent of the HTTP library."""

    status_code: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes
    text: str
    is_text: bool
    json: Any
    is_json: bool
    json_error: str | None
    elapsed_ms: float
    url: str
    redirects: list[RedirectHop] = field(default_factory=list)

    def header(self, name: str) -> str | None:
        """Case-insensitive header lookup; repeated headers are joined with ', '."""
        values = [value for key, value in self.headers if key.lower() == name.lower()]
        return ", ".join(values) if values else None

    @property
    def content_type(self) -> str:
        return self.header("Content-Type") or ""

    @property
    def size_bytes(self) -> int:
        return len(self.body)


# --------------------------------------------------------------------------
# Connection-level guard
# --------------------------------------------------------------------------


class _PeerCheckMixin:
    """Validates the connected peer address before the connection is used."""

    peer_check: Callable[[str, int, str], None]
    host: str
    port: int

    def _new_conn(self):  # type: ignore[no-untyped-def]
        sock = super()._new_conn()  # type: ignore[misc]
        try:
            self.peer_check(self.host, self.port, sock.getpeername()[0])
        except BaseException:
            sock.close()
            raise
        return sock


def _guarded_pool_classes(peer_check: Callable[[str, int, str], None]) -> dict[str, type]:
    check = staticmethod(peer_check)
    http_conn = type("GuardedHTTPConnection", (_PeerCheckMixin, HTTPConnection), {"peer_check": check})
    https_conn = type("GuardedHTTPSConnection", (_PeerCheckMixin, HTTPSConnection), {"peer_check": check})
    return {
        "http": type("GuardedHTTPConnectionPool", (HTTPConnectionPool,), {"ConnectionCls": http_conn}),
        "https": type("GuardedHTTPSConnectionPool", (HTTPSConnectionPool,), {"ConnectionCls": https_conn}),
    }


class GuardedHTTPAdapter(HTTPAdapter):
    """``requests`` transport adapter whose connections run ``peer_check`` on connect."""

    def __init__(self, peer_check: Callable[[str, int, str], None]) -> None:
        self._pool_classes = _guarded_pool_classes(peer_check)
        super().__init__(max_retries=0)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = self._pool_classes


# --------------------------------------------------------------------------
# Executor
# --------------------------------------------------------------------------


class RequestExecutor:
    def __init__(self, policy: TargetPolicy, limits: ExecutionLimits | None = None) -> None:
        self.policy = policy
        self.limits = limits or ExecutionLimits()

    def execute(self, spec: HttpRequestSpec) -> HttpResponse:
        method = spec.method.upper()
        if method not in ALLOWED_METHODS:
            raise ExecutionError("INVALID_METHOD", f"HTTP method {spec.method!r} is not supported")
        timeout = min(float(spec.timeout_seconds), self.limits.max_timeout_seconds)
        url = spec.full_url()
        body, default_content_type = spec.encoded_body()
        headers = {"User-Agent": USER_AGENT, **spec.headers}
        if body is not None and not _has_header(headers, "Content-Type"):
            headers["Content-Type"] = default_content_type  # type: ignore[assignment]

        started = time.perf_counter()
        deadline = time.monotonic() + timeout
        redirects: list[RedirectHop] = []
        started_local: bool | None = None
        with self._session() as session:
            while True:
                # A request that starts on a public site may never be redirected into a local service.
                checked = self._check_destination(url, allow_local=started_local is not False, hops=len(redirects))
                if started_local is None:
                    started_local = checked.via_local_exception
                response = self._send(session, method, url, headers, body, deadline, timeout)
                try:
                    location = response.headers.get("Location")
                    if spec.follow_redirects and response.status_code in REDIRECT_STATUSES and location:
                        if len(redirects) >= self.limits.max_redirects:
                            raise ExecutionError(
                                "TOO_MANY_REDIRECTS",
                                f"Stopped after {self.limits.max_redirects} redirects (limit reached)",
                            )
                        next_url = _prepare_redirect_url(url, location)
                        redirects.append(RedirectHop(response.status_code, url, next_url))
                        method, body, headers = _redirected_request(
                            response.status_code, method, body, headers, url, next_url
                        )
                        url = next_url
                        continue
                    content = self._read_body(response, deadline, timeout)
                finally:
                    response.close()
                elapsed_ms = (time.perf_counter() - started) * 1000
                return _build_response(response, content, elapsed_ms, url, redirects)

    # -- steps ---------------------------------------------------------------

    def _session(self) -> requests.Session:
        session = requests.Session()
        session.trust_env = False  # ignore *_PROXY, NO_PROXY, .netrc and CA bundle variables
        adapter = GuardedHTTPAdapter(self.policy.check_peer)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def _check_destination(self, url: str, *, allow_local: bool, hops: int) -> CheckedTarget:
        try:
            return self.policy.check_url(url, allow_local=allow_local)
        except TargetPolicyError as exc:
            blocked = None
            if exc.code == "HOST_NOT_ALLOWED" and exc.host:
                blocked = {"host": exc.host, "port": exc.port, "url": url, "after_redirects": hops}
            raise ExecutionError(exc.code, str(exc), blocked=blocked) from None

    def _send(
        self,
        session: requests.Session,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        deadline: float,
        timeout: float,
    ) -> requests.Response:
        remaining = deadline - time.monotonic()
        host = _host_port(url)
        if remaining <= 0:
            raise ExecutionError("TIMEOUT", f"Request to {host} timed out after {timeout:g}s")
        try:
            return session.request(
                method,
                url,
                headers=headers,
                data=body,
                timeout=(remaining, remaining),
                allow_redirects=False,
                stream=True,
            )
        except TargetPolicyError as exc:  # raised by the connect-time peer check
            raise ExecutionError(exc.code, str(exc)) from None
        except requests.exceptions.ConnectTimeout:
            raise ExecutionError("TIMEOUT", f"Timed out connecting to {host} after {timeout:g}s") from None
        except requests.exceptions.ReadTimeout:
            raise ExecutionError("TIMEOUT", f"No response from {host} within {timeout:g}s") from None
        except requests.exceptions.SSLError:
            raise ExecutionError(
                "TLS_ERROR", f"TLS handshake with {host} failed (certificate could not be verified)"
            ) from None
        except requests.exceptions.ConnectionError as exc:
            raise ExecutionError(
                "CONNECTION_FAILED", f"Could not connect to {host} ({_connection_reason(exc)})"
            ) from None
        except requests.exceptions.RequestException as exc:
            raise ExecutionError("REQUEST_FAILED", f"Request to {host} failed ({type(exc).__name__})") from None

    def _read_body(self, response: requests.Response, deadline: float, timeout: float) -> bytes:
        limit = self.limits.max_response_bytes
        declared = (response.headers.get("Content-Length") or "").strip()
        if declared.isdigit() and int(declared) > limit:
            raise ExecutionError(
                "RESPONSE_TOO_LARGE",
                f"Response declares {int(declared):,} bytes, above the {limit:,}-byte limit",
            )
        chunks: list[bytes] = []
        total = 0
        try:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                total += len(chunk)
                if total > limit:
                    raise ExecutionError("RESPONSE_TOO_LARGE", f"Response body exceeded the {limit:,}-byte limit")
                if time.monotonic() > deadline:
                    raise ExecutionError("TIMEOUT", f"Response body was not received within {timeout:g}s")
                chunks.append(chunk)
        except requests.exceptions.ConnectionError as exc:
            if exc.args and isinstance(exc.args[0], ReadTimeoutError):
                raise ExecutionError("TIMEOUT", f"Response body was not received within {timeout:g}s") from None
            raise ExecutionError("RESPONSE_READ_FAILED", "Connection closed while reading the response body") from None
        except requests.exceptions.RequestException as exc:
            raise ExecutionError(
                "RESPONSE_READ_FAILED", f"Could not read the response body ({type(exc).__name__})"
            ) from None
        return b"".join(chunks)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _encode_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    def encode(value: Any) -> Any:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, list):
            return [encode(item) for item in value]
        return str(value)

    return {key: encode(value) for key, value in (params or {}).items()}


def _has_header(headers: Mapping[str, str], name: str) -> bool:
    return any(key.lower() == name.lower() for key in headers)


def _host_port(url: str) -> str:
    try:
        parts = urlsplit(url)
        return parts.netloc.rpartition("@")[2] or "the target"
    except ValueError:
        return "the target"


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or ""), parts.port or default


def _prepare_redirect_url(current_url: str, location: str) -> str:
    try:
        return HttpRequestSpec("GET", urljoin(current_url, location)).full_url()
    except (ExecutionError, ValueError):
        raise ExecutionError("INVALID_REDIRECT", "Redirect Location header is not a valid URL") from None


def _redirected_request(
    status: int,
    method: str,
    body: bytes | None,
    headers: dict[str, str],
    old_url: str,
    new_url: str,
) -> tuple[str, bytes | None, dict[str, str]]:
    """Apply standard redirect semantics, mirroring browsers and ``requests``."""
    headers = dict(headers)
    if (status == 303 and method != "HEAD") or (status in (301, 302) and method == "POST"):
        method, body = "GET", None
        headers = {k: v for k, v in headers.items() if k.lower() not in ("content-type", "content-length")}
    if _origin(old_url) != _origin(new_url):
        # Never forward credentials to a different origin.
        headers = {k: v for k, v in headers.items() if not is_sensitive_key(k)}
    return method, body, headers


def _connection_reason(exc: Exception) -> str:
    """Short, URL-free description of a connection failure (Linux, macOS and Windows wording)."""
    text = str(exc)
    for marker, reason in (
        ("NameResolutionError", "DNS lookup failed"),
        ("Name or service not known", "DNS lookup failed"),
        ("getaddrinfo failed", "DNS lookup failed"),  # Windows: [Errno 11001]
        ("Connection refused", "connection refused"),
        ("actively refused", "connection refused"),  # Windows: WinError 10061
        ("Network is unreachable", "network unreachable"),
        ("WinError 10051", "network unreachable"),
        ("No route to host", "no route to host"),
        ("WinError 10065", "no route to host"),
        ("RemoteDisconnected", "server closed the connection"),
        ("Connection reset", "connection reset"),
        ("forcibly closed", "connection reset"),  # Windows: WinError 10054
    ):
        if marker in text:
            return reason
    return "connection failed"


def _charset(content_type: str) -> str:
    match = _CHARSET.search(content_type)
    if match:
        try:
            return codecs.lookup(match.group(1)).name
        except LookupError:
            pass
    return "utf-8"


def _is_textual(content_type: str, body: bytes) -> bool:
    lowered = content_type.lower()
    if lowered.startswith("text/") or any(kind in lowered for kind in _TEXTUAL_TYPES):
        return True
    if not lowered:
        return b"\x00" not in body[:1024]
    return False


def _json_depth(value: Any) -> int:
    depth, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, (dict, list)):
            depth = max(depth, level)
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, level + 1) for child in children)
    return depth


def _parse_json(text: str, content_type: str) -> tuple[bool, Any, str | None]:
    stripped = text.strip()
    if not stripped:
        return False, None, "Response body is empty"
    if "json" not in content_type.lower() and stripped[0] not in "[{":
        return False, None, f"Response is not JSON (Content-Type: {content_type or 'not set'})"
    try:
        data = json.loads(stripped)
    except RecursionError:
        return False, None, "Response JSON is nested too deeply"
    except ValueError as exc:
        return False, None, f"Response body is not valid JSON ({exc})"
    if _json_depth(data) > MAX_JSON_DEPTH:
        return False, None, "Response JSON is nested too deeply"
    return True, data, None


def _build_response(
    response: requests.Response,
    content: bytes,
    elapsed_ms: float,
    url: str,
    redirects: list[RedirectHop],
) -> HttpResponse:
    headers = list(response.raw.headers.items()) if response.raw is not None else list(response.headers.items())
    content_type = response.headers.get("Content-Type", "")
    is_text = _is_textual(content_type, content)
    text = content.decode(_charset(content_type), errors="replace") if is_text else ""
    is_json, data, json_error = _parse_json(text, content_type) if is_text else (False, None, "Response is binary")
    return HttpResponse(
        status_code=response.status_code,
        reason=response.reason or "",
        headers=[(str(k), str(v)) for k, v in headers],
        body=content,
        text=text,
        is_text=is_text,
        json=data,
        is_json=is_json,
        json_error=json_error,
        elapsed_ms=round(elapsed_ms, 2),
        url=url,
        redirects=redirects,
    )
