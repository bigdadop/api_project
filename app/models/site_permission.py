"""Websites and local ports the user allowed from the dashboard.

These extend ``APITF_ALLOWED_TARGET_HOSTS`` from ``.env``. They are stored so a
site only has to be allowed once. Nothing is ever added automatically: every row
comes from an explicit click (see ``app/services/site_permissions.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from .base import isoformat, utcnow


class AllowedSite(db.Model):
    """A public website the user allowed, optionally with all of its subdomains."""

    __tablename__ = "allowed_sites"
    __table_args__ = (UniqueConstraint("host", "port", name="uq_allowed_sites_host_port"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    host: Mapped[str] = mapped_column(String(253))
    # None means the standard web ports 80 and 443.
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    include_subdomains: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def rules(self) -> list[str]:
        """Allowlist entries in the format the target policy understands."""
        suffix = f":{self.port}" if self.port else ""
        entries = [f"{self.host}{suffix}"]
        if self.include_subdomains:
            entries.append(f"*.{self.host}{suffix}")
        return entries

    @property
    def label(self) -> str:
        site = f"{self.host}:{self.port}" if self.port else self.host
        return f"{site} and its subdomains" if self.include_subdomains else site

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "host": self.host,
            "port": self.port,
            "include_subdomains": self.include_subdomains,
            "created_at": isoformat(self.created_at),
        }


class AllowedLocalPort(db.Model):
    """A port on this computer (localhost, 127.0.0.1, ::1) that tests may call."""

    __tablename__ = "allowed_local_ports"

    id: Mapped[int] = mapped_column(primary_key=True)
    port: Mapped[int] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "port": self.port, "created_at": isoformat(self.created_at)}
