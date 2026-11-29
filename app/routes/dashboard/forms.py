"""Convert dashboard forms to API payloads and validation errors back to form fields.

The dashboard never validates on its own: forms are turned into exactly the
payloads the REST API accepts and passed to the same service functions.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from ...errors import AppError, ConflictError
from ...models import Environment, TestCase

FormErrors = dict[str, str]
GENERAL = "__all__"

TEST_CASE_FIELDS = (
    ("expected.status_code", "expected_status_code"),
    ("expected.response_time_ms", "expected_response_time_ms"),
    ("expected.headers", "expected_headers"),
    ("expected.body_fields", "expected_body_fields"),
    ("expected.json_schema", "expected_json_schema"),
    ("expected", "expected"),
    ("query_params", "query_params"),
    ("headers", "headers"),
    ("body", "body"),
    ("timeout_seconds", "timeout_seconds"),
    ("follow_redirects", "follow_redirects"),
    ("tags", "tags"),
    ("url", "url"),
    ("method", "method"),
    ("name", "name"),
    ("description", "description"),
)
SUITE_FIELDS = (
    ("test_case_ids", "test_case_ids"),
    ("environment_id", "environment_id"),
    ("name", "name"),
    ("description", "description"),
)
ENVIRONMENT_FIELDS = (
    ("variables", "variables"),
    ("secret_refs", "secret_refs"),
    ("base_url", "base_url"),
    ("name", "name"),
    ("description", "description"),
)


def map_errors(exc: AppError, field_map: tuple[tuple[str, str], ...]) -> FormErrors:
    """Attach each validation detail to the form field it belongs to."""
    if isinstance(exc, ConflictError):
        return {"name": exc.message}
    errors: FormErrors = {}
    for detail in exc.details:
        field, message = detail.get("field", ""), detail.get("message", "")
        for prefix, form_field in field_map:
            if field == prefix or field.startswith((prefix + ".", prefix + "[")):
                rest = field[len(prefix) :].lstrip(".")
                errors.setdefault(form_field, f"{rest}: {message}" if rest else message)
                break
        else:
            errors.setdefault(GENERAL, f"{field}: {message}" if field and field != "(root)" else message)
    if not errors:
        errors[GENERAL] = exc.message
    return errors


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------


def parse_json(
    text: str, *, expect: type | tuple[type, ...] | None = None, label: str = "value"
) -> tuple[Any, str | None]:
    """Parse optional JSON input. Returns ``(None, None)`` for empty input."""
    if not text.strip():
        return None, None
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
    if expect is not None and not isinstance(value, expect):
        kind = "a JSON object" if expect is dict else "a JSON object or boolean"
        return None, f"The {label} must be {kind}"
    return value, None


def parse_lines(text: str, separator: str, *, repeatable: bool = False) -> tuple[dict[str, Any], str | None]:
    """Parse ``name<separator>value`` lines; blank lines and ``#`` comments are ignored."""
    result: dict[str, Any] = {}
    example = "Header-Name: value" if separator == ":" else "name=value"
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, found, value = line.partition(separator)
        name, value = name.strip(), value.strip()
        if not found or not name:
            return {}, f"Line {number}: use the format '{example}'"
        if repeatable and name in result:
            previous = result[name]
            result[name] = [*previous, value] if isinstance(previous, list) else [previous, value]
        else:
            result[name] = value
    return result, None


def format_lines(mapping: Mapping[str, Any], separator: str) -> str:
    lines = []
    joiner = ": " if separator == ":" else "="
    for name, value in mapping.items():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, bool):
                item = "true" if item else "false"
            lines.append(f"{name}{joiner}{item}")
    return "\n".join(lines)


def _pretty(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False)


def _number(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() else value


# --------------------------------------------------------------------------
# Test cases
# --------------------------------------------------------------------------


def test_case_payload(form: Mapping[str, str]) -> tuple[dict[str, Any], FormErrors]:
    errors: FormErrors = {}
    payload: dict[str, Any] = {
        "name": form.get("name", ""),
        "description": form.get("description", ""),
        "method": form.get("method", "GET"),
        "url": form.get("url", ""),
        "follow_redirects": form.get("follow_redirects") == "on",
        "tags": [tag.strip() for tag in re.split(r"[,;]", form.get("tags", "")) if tag.strip()],
    }
    timeout = form.get("timeout_seconds", "").strip()
    if timeout:
        try:
            payload["timeout_seconds"] = _number(timeout)
        except ValueError:
            errors["timeout_seconds"] = "Enter a number of seconds, e.g. 10"

    headers, error = parse_lines(form.get("headers", ""), ":")
    if error:
        errors["headers"] = error
    payload["headers"] = headers
    query, error = parse_lines(form.get("query_params", ""), "=", repeatable=True)
    if error:
        errors["query_params"] = error
    payload["query_params"] = query

    body_mode = form.get("body_mode", "none")
    raw_body = form.get("body", "")
    if body_mode == "json":
        body, error = parse_json(raw_body)
        if error or not raw_body.strip():
            errors["body"] = error or "Enter a JSON body or choose 'No body'"
        payload["body"] = body
    elif body_mode == "text":
        payload["body"] = raw_body
    else:
        payload["body"] = None

    expected: dict[str, Any] = {}
    status_text = form.get("expected_status_code", "").strip()
    if status_text:
        codes = parse_status_rules(status_text)
        if codes is None:
            errors["expected_status_code"] = "Enter a status code such as 200 or 2xx, or several like 200, 201"
        else:
            expected["status_code"] = codes[0] if len(codes) == 1 else codes
    time_text = form.get("expected_response_time_ms", "").strip()
    if time_text:
        try:
            expected["response_time_ms"] = _number(time_text)
        except ValueError:
            errors["expected_response_time_ms"] = "Enter a number of milliseconds, e.g. 500"
    for form_field, key, kind, label in (
        ("expected_headers", "headers", dict, "header checks"),
        ("expected_body_fields", "body_fields", dict, "body field checks"),
        ("expected_json_schema", "json_schema", (dict, bool), "JSON Schema"),
    ):
        value, error = parse_json(form.get(form_field, ""), expect=kind, label=label)
        if error:
            errors[form_field] = error
        elif value is not None:
            expected[key] = value
    payload["expected"] = expected
    return payload, errors


def test_case_values(case: TestCase | None, *, copy: bool = False) -> dict[str, str]:
    """Initial form values: defaults for a new case, or the fields of ``case``."""
    if case is None:
        return {
            "method": "GET",
            "url": "{{base_url}}/",
            "body_mode": "none",
            "expected_status_code": "200",
            "expected_response_time_ms": "1000",
        }
    expected = case.expected or {}
    status = expected.get("status_code")
    body = case.body
    body_mode = "none" if body is None else "text" if isinstance(body, str) else "json"
    return {
        "name": f"{case.name} (copy)" if copy else case.name,
        "description": case.description or "",
        "method": case.method,
        "url": case.url,
        "tags": ", ".join(case.tags or []),
        "timeout_seconds": f"{case.timeout_seconds:g}",
        "follow_redirects": "on" if case.follow_redirects else "",
        "headers": format_lines(case.headers or {}, ":"),
        "query_params": format_lines(case.query_params or {}, "="),
        "body_mode": body_mode,
        "body": body if body_mode == "text" else _pretty(body) if body_mode == "json" else "",
        "expected_status_code": ", ".join(map(str, status)) if isinstance(status, list) else str(status or ""),
        "expected_response_time_ms": f"{expected['response_time_ms']:g}" if "response_time_ms" in expected else "",
        "expected_headers": _pretty(expected["headers"]) if expected.get("headers") else "",
        "expected_body_fields": _pretty(expected["body_fields"]) if expected.get("body_fields") else "",
        "expected_json_schema": _pretty(expected["json_schema"]) if "json_schema" in expected else "",
    }


# --------------------------------------------------------------------------
# Suites and environments
# --------------------------------------------------------------------------


def suite_payload(form: Any) -> tuple[dict[str, Any], FormErrors]:
    errors: FormErrors = {}
    environment = form.get("environment_id", "")
    try:
        test_case_ids = [int(value) for value in form.getlist("test_case_ids")]
    except ValueError:
        test_case_ids, errors["test_case_ids"] = [], "Invalid test case selection"
    payload = {
        "name": form.get("name", ""),
        "description": form.get("description", ""),
        "environment_id": int(environment) if environment.isdigit() else None,
        "test_case_ids": test_case_ids,
    }
    return payload, errors


def environment_payload(form: Mapping[str, str]) -> tuple[dict[str, Any], FormErrors]:
    errors: FormErrors = {}
    variables, error = parse_lines(form.get("variables", ""), "=")
    if error:
        errors["variables"] = error
    secret_refs, error = parse_lines(form.get("secret_refs", ""), "=")
    if error:
        errors["secret_refs"] = error
    payload = {
        "name": form.get("name", ""),
        "description": form.get("description", ""),
        "base_url": form.get("base_url", ""),
        "variables": variables,
        "secret_refs": secret_refs,
    }
    return payload, errors


def environment_values(environment: Environment | None) -> dict[str, str]:
    if environment is None:
        return {"base_url": "https://"}
    return {
        "name": environment.name,
        "description": environment.description or "",
        "base_url": environment.base_url,
        "variables": format_lines(environment.variables or {}, "="),
        "secret_refs": format_lines(environment.secret_refs or {}, "="),
    }


def parse_status_rules(text: str) -> list[int | str] | None:
    """Parse "200", "2xx" or "200, 201, 3xx"; return None if any part is invalid."""
    rules: list[int | str] = []
    for part in (part for part in re.split(r"[,\s]+", text.strip().lower()) if part):
        if re.fullmatch(r"[1-5]xx", part):
            rules.append(part)
        elif part.isdigit():
            rules.append(int(part))
        else:
            return None
    return rules or None
