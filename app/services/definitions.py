"""Validation and normalization of test cases, suites, environments and run requests.

Validation happens in two passes:

1. **Structure** - the payload is checked against the JSON Schemas in
   ``app/schemas.py`` (types, required fields, lengths, enums).
2. **Semantics** - rules a schema cannot express: URL templates, header
   injection, placeholder syntax, regular expressions, JSON paths, embedded
   JSON Schemas and configuration-dependent limits.

Both API routes and dashboard forms go through these functions, so the same
rules apply everywhere. Errors are raised as ``ValidationError`` with a
``details`` list of ``{"field", "message"}`` entries.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaValidationError
from jsonschema.exceptions import best_match

from ..errors import ValidationError
from ..schemas import ENVIRONMENT_SCHEMA, RUN_REQUEST_SCHEMA, SUITE_SCHEMA, TEST_CASE_SCHEMA
from .substitution import PLACEHOLDER, find_malformed_placeholders, find_placeholders
from .validators import JSON_TYPES, PathSyntaxError, is_matcher, parse_path, schema_error

# Header names are RFC 9110 tokens; values must not allow header injection.
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}$")
_HEADER_VALUE_FORBIDDEN = re.compile(r"[\r\n\x00]")
# Managed by the HTTP client; overriding them enables request smuggling tricks.
FORBIDDEN_REQUEST_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\\]")
_REQUIRED_PROPERTY = re.compile(r"^'(.+)' is a required property$")
RESERVED_VARIABLES = frozenset({"base_url"})

Details = list[dict[str, str]]


# --------------------------------------------------------------------------
# Test cases
# --------------------------------------------------------------------------


def validate_test_case(
    payload: Any,
    *,
    max_timeout: float,
    default_timeout: float,
    error_code: str = "INVALID_TEST_CASE",
) -> dict[str, Any]:
    """Validate a test case payload and return the normalized definition."""
    data = _prepare(payload, read_only=("id", "created_at", "updated_at", "suite_ids"))
    if isinstance(data.get("method"), str):
        data["method"] = data["method"].strip().upper()
    details = _schema_errors(TEST_CASE_SCHEMA, data)
    if not details:
        details = _test_case_semantic_errors(data, max_timeout)
    _raise_if_errors(details, error_code, "Invalid test case")
    return {
        "name": data["name"],
        "description": data.get("description", ""),
        "method": data["method"],
        "url": data["url"],
        "headers": dict(data.get("headers") or {}),
        "query_params": dict(data.get("query_params") or {}),
        "body": data.get("body"),
        "timeout_seconds": float(data.get("timeout_seconds", default_timeout)),
        "follow_redirects": bool(data.get("follow_redirects", False)),
        "expected": data["expected"],
        "tags": [tag.lower() for tag in data.get("tags", [])],
    }


def _test_case_semantic_errors(data: Mapping[str, Any], max_timeout: float) -> Details:
    details: Details = []
    details += [{"field": "url", "message": message} for message in url_template_errors(data["url"])]

    for name, value in (data.get("headers") or {}).items():
        field = f"headers.{name}"
        if not _HEADER_NAME.match(name):
            details.append({"field": field, "message": "Header name contains invalid characters"})
        elif name.lower() in FORBIDDEN_REQUEST_HEADERS:
            details.append(
                {"field": field, "message": f"The '{name}' header is managed automatically and cannot be set"}
            )
        if _HEADER_VALUE_FORBIDDEN.search(value):
            details.append({"field": field, "message": "Header value must not contain line breaks or NUL characters"})

    for name in data.get("query_params") or {}:
        if not name.strip() or len(name) > 100:
            details.append(
                {"field": f"query_params.{name}", "message": "Query parameter names must be 1-100 characters"}
            )

    for field in ("headers", "query_params", "body"):
        for bad in find_malformed_placeholders(data.get(field)):
            details.append({"field": field, "message": f"Malformed placeholder {bad!r}; use {{{{variable_name}}}}"})

    timeout = data.get("timeout_seconds")
    if timeout is not None and timeout > max_timeout:
        details.append({"field": "timeout_seconds", "message": f"Timeout cannot exceed {max_timeout:g} seconds"})

    details += expected_errors(data["expected"])
    return details


def url_template_errors(url: str) -> list[str]:
    """Problems with a URL template; placeholders are allowed anywhere."""
    malformed = find_malformed_placeholders(url)
    if malformed:
        return [f"Malformed placeholder {malformed[0]!r}; use {{{{variable_name}}}}"]
    if _URL_UNSAFE.search(url):
        return ["URL must not contain spaces, control characters or backslashes (percent-encode them)"]
    if PLACEHOLDER.match(url):
        return []  # scheme and host come from a variable such as {{base_url}}
    sample = PLACEHOLDER.sub("placeholder", url)
    try:
        parts = urlsplit(sample)
    except ValueError:
        return ["URL could not be parsed"]
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ["URL must start with http:// or https:// or with a variable such as {{base_url}}"]
    if "@" in parts.netloc:
        return [
            "URL must not contain credentials (user:password@host); use a header that references an environment secret"
        ]
    return []


def expected_errors(expected: Mapping[str, Any]) -> Details:
    details: Details = []
    for name, rule in (expected.get("headers") or {}).items():
        details += matcher_errors(rule, f"expected.headers.{name}")
    for path, rule in (expected.get("body_fields") or {}).items():
        field = f"expected.body_fields.{path}"
        try:
            parse_path(path)
        except PathSyntaxError as exc:
            details.append({"field": field, "message": str(exc)})
        details += matcher_errors(rule, field)
    pattern = (expected.get("body_text") or {}).get("matches")
    if pattern is not None:
        try:
            re.compile(pattern)
        except re.error as exc:
            details.append(
                {"field": "expected.body_text.matches", "message": f"Not a valid regular expression ({exc})"}
            )
    if "json_schema" in expected:
        problem = schema_error(expected["json_schema"])
        if problem:
            details.append({"field": "expected.json_schema", "message": f"Not a valid JSON Schema: {problem}"})
    return details


def matcher_errors(rule: Any, field: str) -> Details:
    """Validate operator values of a matcher (literal rules are always valid)."""
    if not is_matcher(rule):
        return []
    problems: list[str] = []
    for operator, value in rule.items():
        if operator == "exists" and not isinstance(value, bool):
            problems.append("'exists' must be true or false")
        elif operator == "type" and value not in JSON_TYPES:
            problems.append(f"'type' must be one of {', '.join(JSON_TYPES)}")
        elif operator == "matches":
            if not isinstance(value, str) or len(value) > 500:
                problems.append("'matches' must be a regular expression of at most 500 characters")
            else:
                try:
                    re.compile(value)
                except re.error as exc:
                    problems.append(f"'matches' is not a valid regular expression ({exc})")
        elif operator in ("gt", "gte", "lt", "lte") and (
            not isinstance(value, (int, float)) or isinstance(value, bool)
        ):
            problems.append(f"'{operator}' must be a number")
        elif operator == "length" and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            problems.append("'length' must be a non-negative integer")
        elif operator == "one_of" and not isinstance(value, list):
            problems.append("'one_of' must be a list of values")
    if rule.get("exists") is False and len(rule) > 1:
        problems.append("'exists: false' cannot be combined with other operators")
    return [{"field": field, "message": problem} for problem in problems]


# --------------------------------------------------------------------------
# Suites, environments and run requests
# --------------------------------------------------------------------------


def validate_suite(payload: Any) -> dict[str, Any]:
    data = _prepare(payload, read_only=("id", "created_at", "updated_at", "environment_name", "test_cases"))
    _raise_if_errors(_schema_errors(SUITE_SCHEMA, data), "INVALID_SUITE", "Invalid suite")
    return {
        "name": data["name"],
        "description": data.get("description", ""),
        "environment_id": data.get("environment_id"),
        "test_case_ids": list(data.get("test_case_ids") or []),
    }


def validate_environment(payload: Any) -> dict[str, Any]:
    data = _prepare(payload, read_only=("id", "created_at", "updated_at", "secrets_configured"))
    details = _schema_errors(ENVIRONMENT_SCHEMA, data)
    if not details:
        details = _environment_semantic_errors(data)
    _raise_if_errors(details, "INVALID_ENVIRONMENT", "Invalid environment")
    variables = {name: _stringify(value) for name, value in (data.get("variables") or {}).items()}
    return {
        "name": data["name"],
        "description": data.get("description", ""),
        "base_url": data.get("base_url", "").rstrip("/"),
        "variables": variables,
        "secret_refs": dict(data.get("secret_refs") or {}),
    }


def _environment_semantic_errors(data: Mapping[str, Any]) -> Details:
    details: Details = []
    base_url = data.get("base_url", "")
    if base_url:
        if find_placeholders(base_url) or find_malformed_placeholders(base_url):
            details.append({"field": "base_url", "message": "base_url cannot contain {{placeholders}}"})
        else:
            details += [{"field": "base_url", "message": message} for message in url_template_errors(base_url)]
    variables = set(data.get("variables") or {})
    secrets = set(data.get("secret_refs") or {})
    for name in sorted((variables | secrets) & RESERVED_VARIABLES):
        details.append({"field": name, "message": f"'{name}' is reserved; set it with the base_url field"})
    for name in sorted(variables & secrets):
        details.append(
            {"field": f"secret_refs.{name}", "message": f"'{name}' is defined both as a variable and as a secret"}
        )
    return details


def validate_run_request(payload: Any, *, max_timeout: float, default_timeout: float) -> dict[str, Any]:
    data = _prepare(payload, read_only=())
    targets = [key for key in ("suite_id", "test_case_id", "test_case") if data.get(key) is not None]
    if len(targets) != 1:
        raise ValidationError(
            "Provide exactly one of 'suite_id', 'test_case_id' or 'test_case'",
            code="INVALID_RUN_REQUEST",
            details=[{"field": "(root)", "message": "Exactly one run target is required"}],
        )
    if isinstance(data.get("test_case"), dict):
        data["test_case"] = {"name": "Ad-hoc request", **data["test_case"]}
        definition = validate_test_case(
            data["test_case"],
            max_timeout=max_timeout,
            default_timeout=default_timeout,
            error_code="INVALID_RUN_REQUEST",
        )
        data = {**data, "test_case": definition}
    _raise_if_errors(_schema_errors(RUN_REQUEST_SCHEMA, data), "INVALID_RUN_REQUEST", "Invalid run request")
    return {
        "suite_id": data.get("suite_id"),
        "test_case_id": data.get("test_case_id"),
        "test_case": data.get("test_case"),
        "environment_id": data.get("environment_id"),
    }


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _prepare(payload: Any, read_only: tuple[str, ...]) -> dict[str, Any]:
    """Copy a payload, drop read-only fields and trim the main text fields."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object", code="INVALID_PAYLOAD", status_code=400)
    data = {key: value for key, value in payload.items() if key not in read_only}
    for key in ("name", "description", "url", "base_url"):
        if isinstance(data.get(key), str):
            data[key] = data[key].strip()
    return data


def _schema_errors(schema: Mapping[str, Any], data: Any) -> Details:
    validator = Draft202012Validator(schema)
    details: Details = []
    for error in sorted(validator.iter_errors(data), key=lambda err: [str(p) for p in err.absolute_path]):
        if error.context:  # anyOf/oneOf: report the most relevant branch, not the generic error
            error = best_match([error])
        details.append({"field": _field_name(error), "message": _friendly_message(error)})
    return details


def _field_name(error: SchemaValidationError) -> str:
    parts = [f"[{part}]" if isinstance(part, int) else str(part) for part in error.absolute_path]
    if error.validator == "required":
        # jsonschema yields one error per missing property: "'url' is a required property".
        missing = _REQUIRED_PROPERTY.match(error.message)
        if missing:
            parts.append(missing.group(1))
    return ".".join(parts).replace(".[", "[") or "(root)"


def _friendly_message(error: SchemaValidationError) -> str:
    if error.validator == "required":
        return "This field is required"
    if error.validator == "additionalProperties" and isinstance(error.instance, dict):
        allowed = set((error.schema.get("properties") or {}).keys())
        unknown = sorted(key for key in error.instance if key not in allowed)
        return f"Unknown field(s): {', '.join(unknown)}" if unknown else error.message
    if error.validator == "minLength" and error.validator_value == 1:
        return "This field cannot be empty"
    if error.validator == "minProperties" and error.validator_value == 1:
        return "At least one entry is required"
    if error.validator == "pattern" and isinstance(error.instance, str):
        return f"{error.instance!r} has an invalid format (expected pattern {error.validator_value})"
    return error.message


def _raise_if_errors(details: Details, code: str, prefix: str) -> None:
    if details:
        first = details[0]
        location = "" if first["field"] == "(root)" else f"{first['field']}: "
        more = f" (and {len(details) - 1} more problem(s))" if len(details) > 1 else ""
        raise ValidationError(f"{prefix}: {location}{first['message']}{more}", code=code, details=details)


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
