"""Permissions the user gives in the dashboard: websites and local ports.

* **Websites.** The first time a test reaches a public site that is not allowed
  yet, the dashboard asks once. The answer is stored here, so the same site is
  never asked about again. Nothing is allowed automatically.
* **Local ports.** Local APIs (``localhost:3000``) stay blocked unless the user
  opts in to that exact port. The framework's own port can never be added.

Allowing a site never weakens the SSRF protection: a site that resolves (or
redirects) to a private, loopback or cloud-metadata address is still blocked by
``target_policy.py``. ``build_policy`` combines these rows with ``.env``.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..errors import NotFoundError, ValidationError
from ..extensions import db
from ..models import AllowedLocalPort, AllowedSite
from .target_policy import LOCAL_HOSTNAMES, METADATA_HOSTNAMES, TargetPolicy, non_public_reason

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
STANDARD_PORTS = (80, 443)


def build_policy(config: Mapping[str, Any]) -> TargetPolicy:
    """The outbound policy for runs: ``.env`` settings plus dashboard permissions."""
    extra_hosts = [rule for site in list_sites() for rule in site.rules()]
    local_ports = [entry.port for entry in list_local_ports()]
    return TargetPolicy.from_config(config, extra_hosts=extra_hosts, local_ports=local_ports)


# --------------------------------------------------------------------------
# Websites
# --------------------------------------------------------------------------


def list_sites() -> list[AllowedSite]:
    return list(db.session.scalars(select(AllowedSite).order_by(AllowedSite.host, AllowedSite.port)))


def normalize_site(host: str, port: int | None = None) -> tuple[str, int | None]:
    """Validate a host (and optional port) the user wants to allow; return the stored form."""
    host = (host or "").strip().lower().rstrip(".")
    if host.startswith("*."):
        raise ValidationError("Enter the site itself (example.com); tick 'include subdomains' for *.example.com")
    if not host:
        raise ValidationError("Enter a website such as api.example.com")
    if host.isascii() is False:
        raise ValidationError("Use the ASCII form of international domain names (xn--...)")
    if host in LOCAL_HOSTNAMES or host.endswith(".localhost"):
        raise ValidationError("Local addresses cannot be allowed here; allow a local port under Local APIs instead")
    if host in METADATA_HOSTNAMES:
        raise ValidationError(f"'{host}' is a cloud metadata name and is always blocked")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        reason = non_public_reason(ip)
        if reason:
            raise ValidationError(f"{host} is a {reason}; such addresses are always blocked")
    else:
        labels = host.split(".")
        if len(labels) < 2 or not all(_LABEL.match(label) for label in labels):
            raise ValidationError(f"'{host}' is not a valid public host name such as api.example.com")
    if port is not None:
        if not 1 <= port <= 65535:
            raise ValidationError("Port must be between 1 and 65535")
        if port in STANDARD_PORTS:
            port = None  # the standard web ports are always included
    return host, port


def allow_site(host: str, port: int | None = None, include_subdomains: bool = False) -> AllowedSite:
    """Remember a website. Allowing it again (e.g. now with subdomains) updates the same entry."""
    host, port = normalize_site(host, port)
    if include_subdomains and ipaddress_or_none(host) is not None:
        raise ValidationError("Subdomains only apply to names, not to IP addresses")
    site = db.session.scalar(select(AllowedSite).where(AllowedSite.host == host, AllowedSite.port.is_(port)))
    if site is None:
        site = AllowedSite(host=host, port=port, include_subdomains=include_subdomains)
        db.session.add(site)
    elif include_subdomains:
        site.include_subdomains = True
    _commit()
    return site


def remove_site(site_id: int) -> AllowedSite:
    site = db.session.get(AllowedSite, site_id)
    if site is None:
        raise NotFoundError(f"Allowed site {site_id} was not found")
    db.session.delete(site)
    db.session.commit()
    return site


def ipaddress_or_none(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Local ports
# --------------------------------------------------------------------------


def list_local_ports() -> list[AllowedLocalPort]:
    return list(db.session.scalars(select(AllowedLocalPort).order_by(AllowedLocalPort.port)))


def allow_local_port(port: Any, own_port: int) -> AllowedLocalPort:
    try:
        port = int(str(port).strip())
    except ValueError:
        raise ValidationError("Enter a port number such as 3000") from None
    if not 1 <= port <= 65535:
        raise ValidationError("Port must be between 1 and 65535")
    if port == own_port:
        raise ValidationError(f"Port {port} is this framework's own port and can never be opened to tests")
    entry = db.session.scalar(select(AllowedLocalPort).where(AllowedLocalPort.port == port))
    if entry is None:
        entry = AllowedLocalPort(port=port)
        db.session.add(entry)
        _commit()
    return entry


def remove_local_port(entry_id: int) -> AllowedLocalPort:
    entry = db.session.get(AllowedLocalPort, entry_id)
    if entry is None:
        raise NotFoundError(f"Allowed local port {entry_id} was not found")
    db.session.delete(entry)
    db.session.commit()
    return entry


def _commit() -> None:
    try:
        db.session.commit()
    except IntegrityError:  # two identical requests at the same moment
        db.session.rollback()
        raise ValidationError("This permission was just added; reload the page") from None
