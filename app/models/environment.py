"""Environment model: base URL plus variables used for substitution."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from ..services.secret_store import secret_status
from .base import TimestampMixin, isoformat


class Environment(TimestampMixin, db.Model):
    """A named target configuration such as "Local Mock API" or "Staging".

    ``variables`` holds non-secret values. ``secret_refs`` maps a variable name
    to the *name* of an ``APITF_SECRET_*`` process environment variable; the
    secret value itself is never stored in the database.
    """

    __tablename__ = "environments"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    base_url: Mapped[str] = mapped_column(String(2048), default="")
    variables: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    secret_refs: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "base_url": self.base_url,
            "variables": dict(self.variables or {}),
            "secret_refs": dict(self.secret_refs or {}),
            "secrets_configured": secret_status(self.secret_refs or {}),
            "created_at": isoformat(self.created_at),
            "updated_at": isoformat(self.updated_at),
        }

    def __repr__(self) -> str:
        return f"<Environment {self.id} {self.name!r}>"
