"""Response validators.

Validators are pure functions: they receive the captured response and the
expectations from the test definition and return one ``ValidationOutcome`` per
check. They never perform I/O, which keeps them trivial to unit test.

Supported expectations (all optional, at least one required)::

    "expected": {
      "status_code": 200,                    # or a list: [200, 201], or a class: "2xx"
      "response_time_ms": 500,               # maximum allowed
      "headers": {"Content-Type": "application/json", "X-Request-Id": {"exists": true}},
      "body_fields": {"id": 1, "items[0].price": {"gt": 0}},
      "body_text": {"contains": "Welcome", "not_contains": "Error"},  # any text body, e.g. HTML
      "json_schema": {"type": "object", "required": ["id"]}
    }

Header and body-field rules are either a literal value (exact match) or a
*matcher* object built from the operators in ``MATCHER_OPERATORS``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from jsonschema import FormatChecker
from jsonschema.exceptions import SchemaError
from jsonschema.validators import Draft202012Validator, validator_for
from referencing import Registry
from referencing.exceptions import Unresolvable

from .http_executor import HttpResponse

MATCHER_OPERATORS = (
    "equals",
    "not_equals",
    "exists",
    "type",
    "contains",
    "matches",
    "gt",
    "gte",
    "lt",
    "lte",
    "length",
    "one_of",
)
JSON_TYPES = ("string", "number", "integer", "boolean", "null", "object", "array")
REGEX_SUBJECT_LIMIT = 10_000  # characters a "matches" rule may scan
STATUS_CLASS = re.compile(r"^[1-5]xx$")  # "2xx" = any status from 200 to 299
BODY_TEXT_OPERATORS = ("contains", "not_contains", "matches")
MAX_SCHEMA_ERRORS = 5

_PATH_TOKEN = re.compile(r"\.?([^.\[\]]+)|\[(-?\d+)\]")


@dataclass
class ValidationOutcome:
    check: str  # status_code | response_time | header | body_field | body_text | json_schema
    target: str | None
    passed: bool
    expected: Any
    actual: Any
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def run_validations(expected: Mapping[str, Any], response: HttpResponse) -> list[ValidationOutcome]:
    outcomes: list[ValidationOutcome] = []
    if "status_code" in expected:
        outcomes.append(check_status_code(expected["status_code"], response.status_code))
    if "response_time_ms" in expected:
        outcomes.append(check_response_time(expected["response_time_ms"], response.elapsed_ms))
    for name, rule in (expected.get("headers") or {}).items():
        outcomes.append(check_header(name, rule, response.header(name)))
    for path, rule in (expected.get("body_fields") or {}).items():
        outcomes.append(check_body_field(path, rule, response))
    for operator in BODY_TEXT_OPERATORS:
        if operator in (expected.get("body_text") or {}):
            outcomes.append(check_body_text(operator, expected["body_text"][operator], response))
    if "json_schema" in expected:
        outcomes.append(check_json_schema(expected["json_schema"], response))
    return outcomes


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------


def status_matches(rule: int | str, actual: int) -> bool:
    """``rule`` is an exact code (404) or a class such as "2xx"."""
    if isinstance(rule, str):
        return STATUS_CLASS.match(rule) is not None and actual // 100 == int(rule[0])
    return actual == rule


def check_status_code(expected: int | str | list[int | str], actual: int) -> ValidationOutcome:
    allowed = expected if isinstance(expected, list) else [expected]
    passed = any(status_matches(rule, actual) for rule in allowed)
    wanted = " or ".join(str(code) for code in allowed)
    message = f"Status code is {actual}" if passed else f"Expected status {wanted}, got {actual}"
    return ValidationOutcome("status_code", None, passed, expected, actual, message)


def check_response_time(limit_ms: float, elapsed_ms: float) -> ValidationOutcome:
    passed = elapsed_ms <= limit_ms
    if passed:
        message = f"Responded in {elapsed_ms:.0f} ms (limit {limit_ms:g} ms)"
    else:
        message = f"Response took {elapsed_ms:.0f} ms, exceeding the {limit_ms:g} ms limit"
    return ValidationOutcome("response_time", None, passed, f"<= {limit_ms:g} ms", round(elapsed_ms, 2), message)


def check_header(name: str, rule: Any, actual: str | None) -> ValidationOutcome:
    passed, detail = evaluate_rule(rule, actual, present=actual is not None, label=f"Header '{name}'")
    return ValidationOutcome("header", name, passed, rule, actual, detail)


def check_body_field(path: str, rule: Any, response: HttpResponse) -> ValidationOutcome:
    if not response.is_json:
        message = response.json_error or "Response body is not valid JSON"
        return ValidationOutcome("body_field", path, False, rule, None, message)
    found, actual = resolve_path(response.json, parse_path(path))
    passed, detail = evaluate_rule(rule, actual, present=found, label=f"Field '{path}'")
    return ValidationOutcome("body_field", path, passed, rule, actual if found else None, detail)


def check_body_text(operator: str, value: str, response: HttpResponse) -> ValidationOutcome:
    """Search the response body as text (HTML, plain text, JSON source, ...)."""
    if not response.is_text:
        return ValidationOutcome("body_text", operator, False, value, None, "Response body is binary, not text")
    body = response.text
    if operator == "contains":
        found = value in body
        message = f"Body contains {_short(value)}" if found else f"Body does not contain {_short(value)}"
        return ValidationOutcome("body_text", operator, found, value, "found" if found else "not found", message)
    if operator == "not_contains":
        found = value in body
        message = (
            f"Body contains {_short(value)}, which it must not" if found else f"Body does not contain {_short(value)}"
        )
        return ValidationOutcome("body_text", operator, not found, value, "found" if found else "not found", message)
    match = re.search(value, body[:REGEX_SUBJECT_LIMIT])
    scope = (
        f"the first {REGEX_SUBJECT_LIMIT:,} characters of the body" if len(body) > REGEX_SUBJECT_LIMIT else "the body"
    )
    if match:
        return ValidationOutcome(
            "body_text", operator, True, value, _short(match.group(0), 80), f"/{value}/ found in {scope}"
        )
    return ValidationOutcome("body_text", operator, False, value, "no match", f"/{value}/ not found in {scope}")


def check_json_schema(schema: Any, response: HttpResponse) -> ValidationOutcome:
    if not response.is_json:
        message = response.json_error or "Response body is not valid JSON"
        return ValidationOutcome("json_schema", None, False, "matches schema", None, message)
    try:
        validator = build_schema_validator(schema)
        errors = sorted(validator.iter_errors(response.json), key=lambda err: list(err.absolute_path))
    except Unresolvable as exc:
        message = f"Schema reference could not be resolved ({exc}); remote $ref is disabled"
        return ValidationOutcome("json_schema", None, False, "matches schema", None, message)
    if not errors:
        return ValidationOutcome(
            "json_schema", None, True, "matches schema", "valid", "Response matches the JSON Schema"
        )
    problems = [f"{_json_path(err.absolute_path)}: {err.message}" for err in errors[:MAX_SCHEMA_ERRORS]]
    extra = len(errors) - len(problems)
    message = f"{len(errors)} schema violation(s): " + "; ".join(problems)
    if extra:
        message += f" (+{extra} more)"
    return ValidationOutcome("json_schema", None, False, "matches schema", problems, message)


def build_schema_validator(schema: Any):
    """Create a validator that never fetches remote ``$ref`` documents.

    An empty ``Registry`` without a retrieve function means only references
    inside the schema itself can be resolved - fetching a URL from a schema
    would otherwise be another SSRF path.
    """
    cls = validator_for(schema, default=Draft202012Validator)
    return cls(schema, registry=Registry(), format_checker=FormatChecker())


def schema_error(schema: Any) -> str | None:
    """Return an error message if ``schema`` is not a valid JSON Schema."""
    try:
        validator_for(schema, default=Draft202012Validator).check_schema(schema)
    except SchemaError as exc:
        return f"{_json_path(exc.absolute_path)}: {exc.message}"
    return None


# --------------------------------------------------------------------------
# Matchers
# --------------------------------------------------------------------------


def is_matcher(rule: Any) -> bool:
    """A rule is a matcher when it is a non-empty object made only of operators."""
    return isinstance(rule, dict) and bool(rule) and all(key in MATCHER_OPERATORS for key in rule)


def evaluate_rule(rule: Any, actual: Any, *, present: bool, label: str) -> tuple[bool, str]:
    """Evaluate a literal or matcher rule. Returns ``(passed, message)``."""
    matcher = rule if is_matcher(rule) else {"equals": rule}
    if "exists" in matcher and not matcher["exists"]:
        return (not present, f"{label} is absent" if not present else f"{label} should be absent but is present")
    if not present:
        return False, f"{label} is missing"
    for operator, expected in matcher.items():
        if operator == "exists":
            continue
        ok, reason = _apply_operator(operator, expected, actual)
        if not ok:
            return False, f"{label}: {reason}"
    if set(matcher) == {"exists"}:
        return True, f"{label} is present"
    if set(matcher) == {"equals"}:
        return True, f"{label} equals {_short(actual)}"
    return True, f"{label} matches {_short(rule)}"


def _apply_operator(operator: str, expected: Any, actual: Any) -> tuple[bool, str]:
    if operator == "equals":
        return json_equal(actual, expected), f"expected {_short(expected)}, got {_short(actual)}"
    if operator == "not_equals":
        return not json_equal(actual, expected), f"expected anything except {_short(expected)}"
    if operator == "type":
        actual_type = json_type(actual)
        ok = actual_type == expected or (expected == "number" and actual_type == "integer")
        return ok, f"expected type {expected}, got {actual_type}"
    if operator == "contains":
        return _contains(actual, expected), f"{_short(actual)} does not contain {_short(expected)}"
    if operator == "matches":
        ok = isinstance(actual, str) and re.search(expected, actual[:REGEX_SUBJECT_LIMIT]) is not None
        return ok, f"{_short(actual)} does not match /{expected}/"
    if operator in ("gt", "gte", "lt", "lte"):
        if not _is_number(actual):
            return False, f"expected a number, got {json_type(actual)}"
        ok = {"gt": actual > expected, "gte": actual >= expected, "lt": actual < expected, "lte": actual <= expected}[
            operator
        ]
        symbol = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
        return ok, f"expected {symbol} {expected}, got {_short(actual)}"
    if operator == "length":
        if not isinstance(actual, (str, list, dict)):
            return False, f"expected a string, array or object, got {json_type(actual)}"
        return len(actual) == expected, f"expected length {expected}, got {len(actual)}"
    if operator == "one_of":
        return any(
            json_equal(actual, option) for option in expected
        ), f"{_short(actual)} is not one of {_short(expected)}"
    return False, f"unknown operator '{operator}'"


def _contains(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str):
        return isinstance(expected, str) and expected in actual
    if isinstance(actual, list):
        return any(json_equal(item, expected) for item in actual)
    if isinstance(actual, dict):
        return isinstance(expected, str) and expected in actual
    return False


def json_equal(a: Any, b: Any) -> bool:
    """Deep equality using JSON semantics (``1 == 1.0`` but ``True != 1``)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_number(a) and _is_number(b):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[key], b[key]) for key in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and a == b


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "integer" if value.is_integer() else "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _short(value: Any, limit: int = 120) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# --------------------------------------------------------------------------
# JSON paths: "data.items[0].name", "$.id", "[0].id"
# --------------------------------------------------------------------------


class PathSyntaxError(ValueError):
    pass


def parse_path(path: str) -> list[str | int]:
    text = path.strip()
    if text.startswith("$"):
        text = text[1:]
    tokens: list[str | int] = []
    position = 0
    while position < len(text):
        match = _PATH_TOKEN.match(text, position)
        if not match or match.end() == position:
            raise PathSyntaxError(f"Invalid JSON path {path!r} near position {position}")
        key, index = match.groups()
        tokens.append(int(index) if index is not None else key)
        position = match.end()
    return tokens


def resolve_path(data: Any, tokens: list[str | int]) -> tuple[bool, Any]:
    current = data
    for token in tokens:
        if isinstance(token, int):
            if not isinstance(current, list) or not -len(current) <= token < len(current):
                return False, None
            current = current[token]
        else:
            if not isinstance(current, dict) or token not in current:
                return False, None
            current = current[token]
    return True, current


def _json_path(parts: Any) -> str:
    path = "$"
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path
