"""Outbound request policy - the framework's SSRF boundary.

The request executor sends HTTP requests to URLs that come from user-defined
test cases, so every destination is checked twice:

1. **Before sending** (``check_url``) for the initial URL and for every
   redirect hop: scheme, embedded credentials, host allowlist, and the IP
   addresses the host resolves to.
2. **At connect time** (``check_peer``): the IP address the socket actually
   connected to is checked again before any bytes are sent, which defeats DNS
   rebinding between the first check and the connection.

Loopback, private, link-local, multicast, reserved and cloud-metadata
addresses are always blocked, with two narrow exceptions:

* the bundled mock API: plain HTTP to exactly ``127.0.0.1:<app port>`` with a
  path under ``/mock/api/``;
* opt-in local ports: ``localhost``, ``127.0.0.1`` or ``[::1]`` on a port the
  operator explicitly allowed (never the framework's own port). A redirect from
  a public site can never lead into such a local service.

The host allowlist can never re-enable non-public addresses.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from urllib3.exceptions import LocationParseError
from urllib3.util import parse_url

from ..config import MOCK_API_HOST, MOCK_API_PREFIX

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Iterable[Any]]

DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_URL_LENGTH = 2048

METADATA_IPS = frozenset(
    ipaddress.ip_address(address)
    for address in (
        "169.254.169.254",  # AWS / GCP / Azure / OpenStack / Oracle instance metadata
        "169.254.170.2",  # AWS ECS task metadata
        "fd00:ec2::254",  # AWS instance metadata over IPv6
        "100.100.100.200",  # Alibaba Cloud metadata
        "168.63.129.16",  # Azure WireServer (a public address with special meaning)
        "192.0.0.192",  # Oracle Cloud legacy metadata
    )
)
METADATA_HOSTNAMES = frozenset(
    {"metadata", "metadata.google.internal", "metadata.goog", "instance-data", "instance-data.ec2.internal"}
)

_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")
_UNSAFE_URL_CHARS = re.compile(r"[\x00-\x20\x7f\\]")
_ENCODED_PATH_TRICKS = re.compile(r"%(2e|2f|5c)", re.IGNORECASE)
_HOST_CHARS = re.compile(r"^[a-z0-9.\-:]+$")


LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


class TargetPolicyError(Exception):
    """A destination was rejected by the policy (or could not be resolved).

    ``host`` and ``port`` are set when the destination was refused only because
    it is not allowed yet (``HOST_NOT_ALLOWED``), so the dashboard can offer to
    allow exactly that site.
    """

    def __init__(
        self, message: str, code: str = "BLOCKED_DESTINATION", *, host: str | None = None, port: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.host = host
        self.port = port


def parse_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host.strip("[]").split("%", 1)[0])
    except ValueError:
        return None


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """IPv4 address tunnelled inside an IPv6 address (mapped, 6to4, Teredo, NAT64)."""
    if ip.ipv4_mapped:
        return ip.ipv4_mapped
    if ip.sixtofour:
        return ip.sixtofour
    if ip.teredo:
        return ip.teredo[1]
    if ip in _NAT64_PREFIX:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def non_public_reason(ip: IPAddress) -> str | None:
    """Explain why ``ip`` is not a public destination, or return None if it is."""
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            reason = non_public_reason(embedded)
            if reason:
                return f"{reason} (embedded in an IPv6 address)"
    if ip in METADATA_IPS:
        return "cloud metadata service address"
    if ip.is_loopback:
        return "loopback address"
    if ip.is_unspecified:
        return "unspecified address"
    if ip.is_link_local:
        return "link-local address"
    if ip.is_private:
        return "private network address"
    if ip.is_multicast:
        return "multicast address"
    if ip.is_reserved:
        return "reserved address"
    if not ip.is_global:
        return "non-public address"
    return None


@dataclass(frozen=True)
class AllowRule:
    """One allowlist entry: ``host``, ``host:port``, ``*.domain`` or ``*.domain:port``.

    Without an explicit port only the standard ports 80 and 443 are allowed.
    """

    host: str
    port: int | None = None
    wildcard: bool = False

    @classmethod
    def parse(cls, entry: str) -> AllowRule:
        text = entry.strip().lower()
        port: int | None = None
        if text.startswith("["):
            host, closed, rest = text[1:].partition("]")
            if not closed:
                raise ValueError(f"Invalid allowlist entry {entry!r}")
            if rest:
                if not rest.startswith(":") or not rest[1:].isdigit():
                    raise ValueError(f"Invalid allowlist entry {entry!r}")
                port = int(rest[1:])
        else:
            host, sep, port_text = text.rpartition(":")
            if sep and port_text.isdigit() and ":" not in host:
                port = int(port_text)
            else:
                host = text
        wildcard = host.startswith("*.")
        if wildcard:
            host = host[2:]
        host = host.rstrip(".")
        if not host or not _HOST_CHARS.match(host) or (port is not None and not 1 <= port <= 65535):
            raise ValueError(f"Invalid allowlist entry {entry!r}")
        return cls(host=host, port=port, wildcard=wildcard)

    def matches_host(self, host: str) -> bool:
        return host.endswith("." + self.host) if self.wildcard else host == self.host

    def matches(self, host: str, port: int) -> bool:
        if not self.matches_host(host):
            return False
        return port == self.port if self.port is not None else port in (80, 443)

    def __str__(self) -> str:
        host = f"*.{self.host}" if self.wildcard else self.host
        if ":" in host:
            host = f"[{host}]"
        return f"{host}:{self.port}" if self.port is not None else host


@dataclass(frozen=True)
class MockTarget:
    """The single local destination the policy allows: the bundled mock API."""

    host: str
    port: int
    path_prefix: str = MOCK_API_PREFIX + "/"

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}{self.path_prefix}"


@dataclass(frozen=True)
class CheckedTarget:
    url: str
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]
    via_mock_exception: bool
    via_local_exception: bool = False


def _system_resolver(host: str, port: int) -> Iterable[Any]:
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


class TargetPolicy:
    def __init__(
        self,
        allowed_hosts: Iterable[str] = (),
        mock_target: MockTarget | None = None,
        resolver: Resolver | None = None,
        *,
        local_ports: Iterable[int] = (),
        own_port: int | None = None,
    ) -> None:
        self.allow_rules = tuple(AllowRule.parse(entry) for entry in allowed_hosts)
        self.mock_target = mock_target
        self._resolver = resolver or _system_resolver
        self.own_port = own_port
        # The framework's own port can never be opened this way (it serves its API).
        self.local_ports = frozenset(port for port in local_ports if port != own_port)

    @classmethod
    def from_config(
        cls, config: Mapping[str, Any], *, extra_hosts: Iterable[str] = (), local_ports: Iterable[int] = ()
    ) -> TargetPolicy:
        """Policy from ``.env`` settings plus permissions given in the dashboard (if any)."""
        mock = MockTarget(MOCK_API_HOST, int(config["PORT"])) if config["MOCK_API_ENABLED"] else None
        hosts = [*config["ALLOWED_TARGET_HOSTS"], *extra_hosts]
        return cls(hosts, mock, local_ports=local_ports, own_port=int(config["PORT"]))

    def describe(self) -> dict[str, Any]:
        """Human-readable summary of the policy (shown on the dashboard)."""
        return {
            "allowed_hosts": [str(rule) for rule in self.allow_rules],
            "mock_api_exception": self.mock_target.base_url if self.mock_target else None,
            "local_ports": sorted(self.local_ports),
        }

    # -- pre-request check ---------------------------------------------------

    def check_url(self, url: str, *, allow_local: bool = True) -> CheckedTarget:
        """Validate a destination URL; raise :class:`TargetPolicyError` if it is not allowed.

        ``allow_local=False`` is used for redirect hops of a request that did not
        start on this computer: a public site must never redirect into a local service.
        """
        if len(url) > MAX_URL_LENGTH:
            raise TargetPolicyError(f"URL is longer than {MAX_URL_LENGTH} characters", code="INVALID_URL")
        if _UNSAFE_URL_CHARS.search(url):
            raise TargetPolicyError("URL contains whitespace, control characters or backslashes", code="INVALID_URL")
        try:
            parsed = parse_url(url)
        except LocationParseError:
            raise TargetPolicyError("URL could not be parsed", code="INVALID_URL") from None

        scheme = (parsed.scheme or "").lower()
        if scheme not in DEFAULT_PORTS:
            raise TargetPolicyError("Only http:// and https:// URLs are allowed", code="INVALID_URL")
        if parsed.auth is not None:
            raise TargetPolicyError(
                "URLs must not contain credentials (user:password@host); send credentials "
                "in headers that reference environment secrets",
                code="URL_CREDENTIALS",
            )
        host = (parsed.host or "").lower().strip("[]").rstrip(".")
        if not host:
            raise TargetPolicyError("URL has no host", code="INVALID_URL")
        port = parsed.port or DEFAULT_PORTS[scheme]

        if self._is_mock_origin(scheme, host, port):
            self._check_mock_path(parsed.path or "/")
            return CheckedTarget(url, scheme, host, port, (host,), via_mock_exception=True)

        if host in LOCAL_HOSTNAMES:
            if port in self.local_ports:
                if not allow_local:
                    raise TargetPolicyError(
                        f"A redirect tried to reach the local service at {host}:{port}; redirects from "
                        "a site on the internet into this computer are always blocked"
                    )
                loopback = ("::1",) if host == "::1" else ("127.0.0.1",)
                return CheckedTarget(url, scheme, host, port, loopback, False, via_local_exception=True)
            raise TargetPolicyError(self._local_port_message(host, port))

        if host in METADATA_HOSTNAMES:
            raise TargetPolicyError(f"'{host}' is a cloud metadata hostname and is always blocked")
        if host == "localhost" or host.endswith(".localhost"):  # always loopback (RFC 6761)
            raise TargetPolicyError(self._non_public_message(f"'{host}'", "loopback name"))
        literal = parse_ip(host)
        if literal is not None:
            reason = non_public_reason(literal)
            if reason:
                raise TargetPolicyError(self._non_public_message(f"Destination {literal}", reason))
        if not any(rule.matches(host, port) for rule in self.allow_rules):
            raise TargetPolicyError(
                self._not_allowed_message(host, port), code="HOST_NOT_ALLOWED", host=host, port=port
            )

        addresses = self._resolve(host, port)
        for address in addresses:
            reason = non_public_reason(ipaddress.ip_address(address))
            if reason:
                raise TargetPolicyError(self._non_public_message(f"'{host}' resolves to {address}, which", reason))
        return CheckedTarget(url, scheme, host, port, addresses, via_mock_exception=False)

    # -- connect-time check --------------------------------------------------

    def check_peer(self, host: str, port: int, peer_ip: str) -> None:
        """Validate the address a socket actually connected to (DNS rebinding defence)."""
        ip = parse_ip(peer_ip)
        if ip is None:
            raise TargetPolicyError(f"Could not determine the connected address for '{host}'")
        host = host.lower().strip("[]").rstrip(".")
        if self.mock_target and (host, port) == (self.mock_target.host, self.mock_target.port) and ip.is_loopback:
            return
        if host in LOCAL_HOSTNAMES and port in self.local_ports and ip.is_loopback:
            return  # an opted-in local API (check_url already refused redirects into it)
        reason = non_public_reason(ip)
        if reason:
            raise TargetPolicyError(
                f"Connection to '{host}' reached {ip}, a {reason}; the request was aborted "
                "before any data was sent (possible DNS rebinding)"
            )

    # -- helpers -------------------------------------------------------------

    def _is_mock_origin(self, scheme: str, host: str, port: int) -> bool:
        mock = self.mock_target
        return mock is not None and scheme == "http" and host == mock.host and port == mock.port

    def _check_mock_path(self, path: str) -> None:
        assert self.mock_target is not None
        if _ENCODED_PATH_TRICKS.search(path) or any(seg in (".", "..") for seg in path.split("/")):
            raise TargetPolicyError("Dot segments and encoded slashes are not allowed in mock API paths")
        if not (path + "/").startswith(self.mock_target.path_prefix):
            raise TargetPolicyError(
                f"Only the bundled mock API ({self.mock_target.base_url}) may be called on this "
                "local address; other local paths are blocked"
            )

    def _resolve(self, host: str, port: int) -> tuple[str, ...]:
        literal = parse_ip(host)
        if literal is not None:
            return (str(literal),)
        try:
            infos = self._resolver(host, port)
            addresses = tuple(sorted({str(parse_ip(str(info[4][0]))) for info in infos}))
        except (OSError, UnicodeError):
            raise TargetPolicyError(f"Could not resolve host '{host}'", code="DNS_RESOLUTION_FAILED") from None
        if not addresses:
            raise TargetPolicyError(f"Host '{host}' did not resolve to any address", code="DNS_RESOLUTION_FAILED")
        return addresses

    def _non_public_message(self, subject: str, reason: str) -> str:
        message = (
            f"{subject} is a {reason}. Loopback, private, link-local and cloud metadata destinations are always blocked"
        )
        if self.mock_target:
            message += f"; the only local exception is the bundled mock API at {self.mock_target.base_url}"
        return message

    def _local_port_message(self, host: str, port: int) -> str:
        if port == self.own_port:
            return f"{host}:{port} is this framework's own port and is always blocked" + (
                f"; the only exception is the bundled mock API at {self.mock_target.base_url}"
                if self.mock_target
                else ""
            )
        return (
            f"'{host}' on port {port} is a loopback (local) address. Local APIs are blocked unless you allow "
            "their port (Settings, Local APIs); other local ports stay blocked"
        )

    def _not_allowed_message(self, host: str, port: int) -> str:
        if any(rule.matches_host(host) for rule in self.allow_rules):
            return (
                f"Port {port} is not allowed for host '{host}'. Add '{host}:{port}' to "
                "APITF_ALLOWED_TARGET_HOSTS to permit it"
            )
        return (
            f"Host '{host}' is not in the target allowlist. Allow it once in the dashboard "
            "(Quick test or Settings) or add it to APITF_ALLOWED_TARGET_HOSTS "
            "(only for APIs you are authorized to test)"
        )
