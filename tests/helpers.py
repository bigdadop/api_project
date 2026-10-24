"""Helpers shared by test modules (imported explicitly, unlike fixtures)."""

from __future__ import annotations

import json
from typing import Any

from app.services.http_executor import HttpResponse

MOCK_TOKEN = "mock-demo-token"
MOCK_PASSWORD = "demo-password"
CSRF_TOKEN = "test-csrf-token"


def make_response(
    status_code: int = 200,
    headers: list[tuple[str, str]] | None = None,
    json_body: Any = None,
    text: str | None = None,
    elapsed_ms: float = 12.5,
) -> HttpResponse:
    """Build a captured response for validator tests (no network involved)."""
    if text is None:
        text = json.dumps(json_body) if json_body is not None else ""
    is_json = json_body is not None
    return HttpResponse(
        status_code=status_code,
        reason="OK",
        headers=headers if headers is not None else [("Content-Type", "application/json")],
        body=text.encode(),
        text=text,
        is_text=True,
        json=json_body,
        is_json=is_json,
        json_error=None if is_json else "Response is not JSON",
        elapsed_ms=elapsed_ms,
        url="https://api.example.com/x",
    )


def valid_test_case(**overrides: Any) -> dict[str, Any]:
    """A minimal valid test case payload."""
    payload = {
        "name": "Get product",
        "method": "GET",
        "url": "{{base_url}}/products/1",
        "expected": {"status_code": 200},
    }
    payload.update(overrides)
    return payload
