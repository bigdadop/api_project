"""JSON Schemas (draft 2020-12) for REST API request bodies.

The same schemas validate incoming payloads (``app/services/definitions.py``)
and are embedded in the OpenAPI 3.1 document (``app/openapi.py``), so the API
documentation cannot drift from what the API actually accepts.
"""

from __future__ import annotations

from .services.validators import JSON_TYPES

HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
VARIABLE_NAME_PATTERN = "^[A-Za-z_][A-Za-z0-9_]{0,63}$"
SECRET_REF_PATTERN = "^APITF_SECRET_[A-Z0-9_]{1,64}$"

_NAME = {"type": "string", "minLength": 1, "maxLength": 200}
_DESCRIPTION = {"type": "string", "maxLength": 2000}
_STATUS_CODE = {"type": "integer", "minimum": 100, "maximum": 599}
_STATUS_RULE = {
    "anyOf": [_STATUS_CODE, {"type": "string", "pattern": "^[1-5]xx$", "description": 'A class such as "2xx".'}]
}
_BODY_TEXT = {"type": "string", "minLength": 1, "maxLength": 1000}
_SCALAR = {"type": ["string", "number", "boolean"]}

MATCHER_SCHEMA = {
    "type": "object",
    "title": "Matcher",
    "description": (
        "Operator object; every operator present must pass. An object whose keys are all "
        'operators is treated as a matcher - use {"equals": {...}} to compare against such '
        "an object literally."
    ),
    "minProperties": 1,
    "additionalProperties": False,
    "properties": {
        "equals": {"description": "Deep equality (JSON semantics)."},
        "not_equals": {"description": "Anything except this value."},
        "exists": {"type": "boolean", "description": "true: must be present; false: must be absent."},
        "type": {"enum": list(JSON_TYPES)},
        "contains": {"description": "Substring of a string, element of an array, or key of an object."},
        "matches": {"type": "string", "maxLength": 500, "description": "Python regular expression (re.search)."},
        "gt": {"type": "number"},
        "gte": {"type": "number"},
        "lt": {"type": "number"},
        "lte": {"type": "number"},
        "length": {"type": "integer", "minimum": 0},
        "one_of": {"type": "array", "maxItems": 50},
    },
}

EXPECTED_SCHEMA = {
    "type": "object",
    "title": "Expectations",
    "description": "Checks applied to the response. A test passes only if every check passes.",
    "minProperties": 1,
    "additionalProperties": False,
    "properties": {
        "status_code": {
            "description": 'Expected status code (404), class ("2xx") or a list of them ([200, "3xx"]).',
            "anyOf": [
                _STATUS_RULE,
                {"type": "array", "items": _STATUS_RULE, "minItems": 1, "maxItems": 20, "uniqueItems": True},
            ],
        },
        "response_time_ms": {
            "type": "number",
            "exclusiveMinimum": 0,
            "maximum": 600000,
            "description": "Maximum allowed response time in milliseconds (full body received).",
        },
        "headers": {
            "type": "object",
            "maxProperties": 50,
            "description": "Response header checks (names are case-insensitive): exact string or matcher.",
            "additionalProperties": {"anyOf": [{"type": "string", "maxLength": 1000}, MATCHER_SCHEMA]},
        },
        "body_fields": {
            "type": "object",
            "maxProperties": 100,
            "description": "JSON path (e.g. 'items[0].name') to a literal value or matcher.",
            "additionalProperties": True,
        },
        "body_text": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": False,
            "description": "Search the response body as text (works for HTML and plain text too).",
            "properties": {
                "contains": {**_BODY_TEXT, "description": "Text that must appear (case-sensitive)."},
                "not_contains": {**_BODY_TEXT, "description": "Text that must not appear (case-sensitive)."},
                "matches": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": "Python regular expression searched in the first 10,000 characters.",
                },
            },
        },
        "json_schema": {
            "type": ["object", "boolean"],
            "description": "JSON Schema the response body must satisfy (remote $ref is disabled).",
        },
    },
}

TEST_CASE_SCHEMA = {
    "type": "object",
    "title": "TestCaseInput",
    "additionalProperties": False,
    "required": ["name", "method", "url", "expected"],
    "properties": {
        "name": _NAME,
        "description": _DESCRIPTION,
        "method": {"type": "string", "enum": HTTP_METHODS},
        "url": {
            "type": "string",
            "minLength": 1,
            "maxLength": 2048,
            "description": "Absolute URL or template such as '{{base_url}}/products/{{product_id}}'.",
        },
        "headers": {
            "type": "object",
            "maxProperties": 50,
            "additionalProperties": {"type": "string", "maxLength": 8192},
            "description": "Request headers; values may contain {{placeholders}}.",
        },
        "query_params": {
            "type": "object",
            "maxProperties": 50,
            "additionalProperties": {"anyOf": [_SCALAR, {"type": "array", "items": _SCALAR, "maxItems": 50}]},
        },
        "body": {
            "description": "Request body: any JSON value is sent as application/json, a string is sent as "
            "raw text, null sends no body. String values may contain {{placeholders}}."
        },
        "timeout_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 120},
        "follow_redirects": {"type": "boolean", "default": False},
        "tags": {
            "type": "array",
            "maxItems": 10,
            "uniqueItems": True,
            "items": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,29}$"},
        },
        "expected": EXPECTED_SCHEMA,
    },
    "examples": [
        {
            "name": "Get one product",
            "method": "GET",
            "url": "{{base_url}}/products/1",
            "headers": {"Accept": "application/json"},
            "expected": {"status_code": 200, "response_time_ms": 1000, "body_fields": {"id": 1}},
        }
    ],
}

SUITE_SCHEMA = {
    "type": "object",
    "title": "SuiteInput",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": _NAME,
        "description": _DESCRIPTION,
        "environment_id": {
            "type": ["integer", "null"],
            "minimum": 1,
            "description": "Default environment used when a run does not specify one.",
        },
        "test_case_ids": {
            "type": "array",
            "maxItems": 200,
            "uniqueItems": True,
            "items": {"type": "integer", "minimum": 1},
            "description": "Test cases in execution order.",
        },
    },
}

ENVIRONMENT_SCHEMA = {
    "type": "object",
    "title": "EnvironmentInput",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 100},
        "description": _DESCRIPTION,
        "base_url": {
            "type": "string",
            "maxLength": 2048,
            "description": "Available to tests as {{base_url}}.",
        },
        "variables": {
            "type": "object",
            "maxProperties": 100,
            "propertyNames": {"pattern": VARIABLE_NAME_PATTERN},
            "additionalProperties": _SCALAR,
            "description": "Non-secret variables, available as {{name}}.",
        },
        "secret_refs": {
            "type": "object",
            "maxProperties": 50,
            "propertyNames": {"pattern": VARIABLE_NAME_PATTERN},
            "additionalProperties": {"type": "string", "pattern": SECRET_REF_PATTERN},
            "description": "Variable name -> name of an APITF_SECRET_* process environment variable. "
            "Values are read at run time and never stored or returned.",
        },
    },
    "examples": [
        {
            "name": "Staging",
            "base_url": "https://staging.example.com/api",
            "variables": {"product_id": "1"},
            "secret_refs": {"api_token": "APITF_SECRET_STAGING_TOKEN"},
        }
    ],
}

RUN_REQUEST_SCHEMA = {
    "type": "object",
    "title": "RunRequest",
    "description": "Provide exactly one of suite_id, test_case_id or test_case (an ad-hoc definition).",
    "additionalProperties": False,
    "properties": {
        "suite_id": {"type": "integer", "minimum": 1},
        "test_case_id": {"type": "integer", "minimum": 1},
        "test_case": TEST_CASE_SCHEMA,
        "environment_id": {"type": ["integer", "null"], "minimum": 1},
    },
    "oneOf": [{"required": ["suite_id"]}, {"required": ["test_case_id"]}, {"required": ["test_case"]}],
}
