"""AI explanations of failed results, kept so each result is explained only once."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from .base import isoformat, utcnow


class AIExplanation(db.Model):
    """A model's explanation of one failed result. Deleted together with the run."""

    __tablename__ = "ai_explanations"

    id: Mapped[int] = mapped_column(primary_key=True)
    result_id: Mapped[int] = mapped_column(ForeignKey("test_results.id", ondelete="CASCADE"), unique=True, index=True)
    model: Mapped[str] = mapped_column(String(100))
    # {"cause": ..., "fix": ..., "next_check": ...} - plain text, shown escaped.
    content: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    seconds: Mapped[float | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "model": self.model,
            **self.content,
            "seconds": self.seconds,
            "created_at": isoformat(self.created_at),
        }
