"""OpenAPI 3.1 description of the REST API.

Request-body schemas are imported from ``app/schemas.py`` - the exact schemas
used to validate requests - so the documentation cannot drift from the
implementation. A test checks that every API route is documented.
"""

from __future__ import annotations

import copy
from typing import Any

from .schemas import (
    ENVIRONMENT_SCHEMA,
    EXPECTED_SCHEMA,
    MATCHER_SCHEMA,
    RUN_REQUEST_SCHEMA,
    SUITE_SCHEMA,
    TEST_CASE_SCHEMA,
)


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


def _json_response(description: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {"description": description, "content": {"application/json": {"schema": schema}}}


def _json_body(schema_name: str) -> dict[str, Any]:
    return {"required": True, "content": {"application/json": {"schema": _ref(schema_name)}}}


def _id_param(name: str, description: str) -> dict[str, Any]:
    return {
        "name": name,
        "in": "path",
        "required": True,
        "description": description,
        "schema": {"type": "integer", "minimum": 1},
    }


def _list_of(name: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"items": {"type": "array", "items": _ref(name)}, "total": {"type": "integer"}},
    }


def _output_schema(input_schema: dict[str, Any], title: str, extra: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(input_schema)
    for key in ("additionalProperties", "examples", "required"):
        schema.pop(key, None)
    schema["title"] = title
    schema["properties"] = {"id": {"type": "integer"}, **schema["properties"], **extra}
    return schema


_TIMESTAMPS = {
    "created_at": {"type": "string", "format": "date-time"},
    "updated_at": {"type": "string", "format": "date-time"},
}

ERRORS = {
    "BadRequest": _json_response("Malformed request (invalid JSON, bad query parameter)", _ref("Error")),
    "NotFound": _json_response("The resource does not exist", _ref("Error")),
    "Conflict": _json_response("A record with the same name already exists", _ref("Error")),
    "UnsupportedMediaType": _json_response("Content-Type must be application/json", _ref("Error")),
    "ValidationFailed": _json_response("The payload failed validation; see error.details", _ref("Error")),
}


def _errors(*names: str) -> dict[str, Any]:
    codes = {
        "BadRequest": "400",
        "NotFound": "404",
        "Conflict": "409",
        "UnsupportedMediaType": "415",
        "ValidationFailed": "422",
    }
    return {codes[name]: {"$ref": f"#/components/responses/{name}"} for name in names}


def _crud_paths(
    collection: str,
    item_param: str,
    tag: str,
    label: str,
    input_name: str,
    output_name: str,
    list_params: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    item_path = f"/{collection}/{{{item_param}}}"
    param = _id_param(item_param, f"{label} id")
    return {
        f"/{collection}": {
            "get": {
                "tags": [tag],
                "summary": f"List {label.lower()}s",
                "parameters": list_params or [],
                "responses": {"200": _json_response(f"All {label.lower()}s", _list_of(output_name))},
            },
            "post": {
                "tags": [tag],
                "summary": f"Create a {label.lower()}",
                "requestBody": _json_body(input_name),
                "responses": {
                    "201": _json_response(
                        f"The created {label.lower()} (Location header points to it)", _ref(output_name)
                    ),
                    **_errors("BadRequest", "Conflict", "UnsupportedMediaType", "ValidationFailed"),
                },
            },
        },
        item_path: {
            "parameters": [param],
            "get": {
                "tags": [tag],
                "summary": f"Get a {label.lower()}",
                "responses": {"200": _json_response(label, _ref(output_name)), **_errors("NotFound")},
            },
            "put": {
                "tags": [tag],
                "summary": f"Replace a {label.lower()}",
                "requestBody": _json_body(input_name),
                "responses": {
                    "200": _json_response(f"The updated {label.lower()}", _ref(output_name)),
                    **_errors("BadRequest", "NotFound", "Conflict", "UnsupportedMediaType", "ValidationFailed"),
                },
            },
            "delete": {
                "tags": [tag],
                "summary": f"Delete a {label.lower()}",
                "responses": {"204": {"description": "Deleted"}, **_errors("NotFound")},
            },
        },
    }


def build_openapi_spec() -> dict[str, Any]:
    from . import __version__

    run_id = _id_param("run_id", "Run id")
    test_case_list_params = [
        {"name": "q", "in": "query", "schema": {"type": "string"}, "description": "Search in name and URL"},
        {"name": "tag", "in": "query", "schema": {"type": "string"}},
        {
            "name": "method",
            "in": "query",
            "schema": {"type": "string", "enum": TEST_CASE_SCHEMA["properties"]["method"]["enum"]},
        },
    ]
    paths: dict[str, Any] = {
        "/health": {
            "get": {
                "tags": ["System"],
                "summary": "Health check",
                "responses": {
                    "200": _json_response("Service and database are healthy", _ref("Health")),
                    "503": _json_response("Database unavailable", _ref("Health")),
                },
            }
        },
        "/openapi.json": {
            "get": {
                "tags": ["System"],
                "summary": "This OpenAPI document",
                "responses": {"200": {"description": "OpenAPI 3.1 document", "content": {"application/json": {}}}},
            }
        },
        **_crud_paths(
            "test-cases", "case_id", "Test cases", "Test case", "TestCaseInput", "TestCase", test_case_list_params
        ),
        **_crud_paths("suites", "suite_id", "Suites", "Suite", "SuiteInput", "Suite"),
        **_crud_paths(
            "environments", "environment_id", "Environments", "Environment", "EnvironmentInput", "Environment"
        ),
        "/runs": {
            "get": {
                "tags": ["Runs"],
                "summary": "List execution history (newest first)",
                "parameters": [
                    {
                        "name": "status",
                        "in": "query",
                        "schema": {"type": "string", "enum": ["running", "passed", "failed", "error"]},
                    },
                    {
                        "name": "kind",
                        "in": "query",
                        "schema": {"type": "string", "enum": ["suite", "test_case", "adhoc"]},
                    },
                    {"name": "suite_id", "in": "query", "schema": {"type": "integer"}},
                    {
                        "name": "limit",
                        "in": "query",
                        "schema": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                    },
                    {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0, "default": 0}},
                ],
                "responses": {
                    "200": _json_response(
                        "A page of runs",
                        {
                            "type": "object",
                            "properties": {
                                "items": {"type": "array", "items": _ref("RunSummary")},
                                "total": {"type": "integer"},
                                "limit": {"type": "integer"},
                                "offset": {"type": "integer"},
                            },
                        },
                    ),
                    **_errors("BadRequest"),
                },
            },
            "post": {
                "tags": ["Runs"],
                "summary": "Run a suite, a saved test case or an ad-hoc definition (synchronous)",
                "description": (
                    "Executes immediately and returns the finished run with per-test results. "
                    "Every outgoing request is subject to the target allowlist and SSRF protections."
                ),
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": _ref("RunRequest"),
                            "examples": {
                                "suite": {"value": {"suite_id": 1, "environment_id": 1}},
                                "test_case": {"value": {"test_case_id": 3, "environment_id": 1}},
                                "adhoc": {
                                    "value": {
                                        "environment_id": 1,
                                        "test_case": {
                                            "name": "Ad-hoc health check",
                                            "method": "GET",
                                            "url": "{{base_url}}/health",
                                            "expected": {"status_code": 200},
                                        },
                                    }
                                },
                            },
                        }
                    },
                },
                "responses": {
                    "201": _json_response("The finished run, including results", _ref("Run")),
                    **_errors("BadRequest", "UnsupportedMediaType", "ValidationFailed"),
                },
            },
        },
        "/runs/{run_id}": {
            "parameters": [run_id],
            "get": {
                "tags": ["Runs"],
                "summary": "Run details with every validation result",
                "responses": {"200": _json_response("The run", _ref("Run")), **_errors("NotFound")},
            },
        },
        "/reports/{run_id}.json": {
            "parameters": [run_id, {"name": "download", "in": "query", "schema": {"type": "boolean"}}],
            "get": {
                "tags": ["Reports"],
                "summary": "Machine-readable JSON report",
                "responses": {"200": _json_response("JSON report", _ref("Report")), **_errors("NotFound")},
            },
        },
        "/reports/{run_id}.html": {
            "parameters": [run_id, {"name": "download", "in": "query", "schema": {"type": "boolean"}}],
            "get": {
                "tags": ["Reports"],
                "summary": "Self-contained HTML report",
                "responses": {
                    "200": {"description": "HTML report", "content": {"text/html": {}}},
                    **_errors("NotFound"),
                },
            },
        },
    }

    validation = {
        "type": "object",
        "properties": {
            "check": {
                "type": "string",
                "enum": ["status_code", "response_time", "header", "body_field", "json_schema"],
            },
            "target": {"type": ["string", "null"], "description": "Header name or JSON path"},
            "passed": {"type": "boolean"},
            "expected": {},
            "actual": {},
            "message": {"type": "string"},
        },
    }
    run_summary = {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "kind": {"type": "string", "enum": ["suite", "test_case", "adhoc"]},
            "target_name": {"type": "string"},
            "suite_id": {"type": ["integer", "null"]},
            "test_case_id": {"type": ["integer", "null"]},
            "environment_id": {"type": ["integer", "null"]},
            "environment_name": {"type": ["string", "null"]},
            "trigger": {"type": "string", "enum": ["api", "dashboard"]},
            "status": {"type": "string", "enum": ["running", "passed", "failed", "error"]},
            "total": {"type": "integer"},
            "passed": {"type": "integer"},
            "failed": {"type": "integer"},
            "errors": {"type": "integer"},
            "pass_rate": {"type": ["number", "null"]},
            "error_message": {"type": ["string", "null"]},
            "started_at": {"type": "string", "format": "date-time"},
            "finished_at": {"type": ["string", "null"], "format": "date-time"},
            "duration_ms": {"type": ["number", "null"]},
        },
    }
    test_result = {
        "type": "object",
        "description": "Outcome of one test case. All values are redacted before storage.",
        "properties": {
            "id": {"type": "integer"},
            "position": {"type": "integer"},
            "test_case_id": {"type": ["integer", "null"]},
            "test_case_name": {"type": "string"},
            "method": {"type": "string"},
            "url": {"type": "string", "description": "Resolved, sanitized URL"},
            "status": {"type": "string", "enum": ["passed", "failed", "error"]},
            "status_code": {"type": ["integer", "null"]},
            "response_time_ms": {"type": ["number", "null"]},
            "duration_ms": {"type": ["number", "null"]},
            "summary": {"type": "string", "description": "Failure reason or success summary"},
            "error_code": {"type": ["string", "null"], "examples": ["BLOCKED_DESTINATION", "TIMEOUT"]},
            "validations": {"type": "array", "items": _ref("Validation")},
            "request": {"type": "object"},
            "response": {"type": ["object", "null"]},
            "started_at": {"type": "string", "format": "date-time"},
        },
    }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Automated API Testing Framework",
            "version": __version__,
            "description": (
                "Define HTTP API tests, group them into suites, run them against approved targets and "
                'review results. All errors use the shape `{"error": {"code", "message", "details"}}`.\n\n'
                "**Security:** this local-first service has no authentication. Keep it bound to 127.0.0.1."
            ),
        },
        "servers": [{"url": "/api/v1", "description": "This server"}],
        "tags": [
            {"name": "System"},
            {"name": "Test cases"},
            {"name": "Suites"},
            {"name": "Environments", "description": "Secret values are never accepted or returned, only references."},
            {"name": "Runs"},
            {"name": "Reports"},
        ],
        "paths": paths,
        "components": {
            "schemas": {
                "Error": {
                    "type": "object",
                    "required": ["error"],
                    "properties": {
                        "error": {
                            "type": "object",
                            "required": ["code", "message"],
                            "properties": {
                                "code": {"type": "string", "examples": ["INVALID_TEST_CASE"]},
                                "message": {"type": "string"},
                                "details": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {"field": {"type": "string"}, "message": {"type": "string"}},
                                    },
                                },
                            },
                        }
                    },
                },
                "Health": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["ok", "degraded"]},
                        "service": {"type": "string"},
                        "version": {"type": "string"},
                        "database": {"type": "string"},
                        "mock_api_enabled": {"type": "boolean"},
                        "time": {"type": "string", "format": "date-time"},
                    },
                },
                "Matcher": MATCHER_SCHEMA,
                "Expectations": EXPECTED_SCHEMA,
                "TestCaseInput": TEST_CASE_SCHEMA,
                "TestCase": _output_schema(
                    TEST_CASE_SCHEMA,
                    "TestCase",
                    {"suite_ids": {"type": "array", "items": {"type": "integer"}}, **_TIMESTAMPS},
                ),
                "SuiteInput": SUITE_SCHEMA,
                "Suite": _output_schema(
                    SUITE_SCHEMA,
                    "Suite",
                    {
                        "environment_name": {"type": ["string", "null"]},
                        "test_cases": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "method": {"type": "string"},
                                    "url": {"type": "string"},
                                },
                            },
                        },
                        **_TIMESTAMPS,
                    },
                ),
                "EnvironmentInput": ENVIRONMENT_SCHEMA,
                "Environment": _output_schema(
                    ENVIRONMENT_SCHEMA,
                    "Environment",
                    {
                        "secrets_configured": {
                            "type": "object",
                            "additionalProperties": {"type": "boolean"},
                            "description": "Whether each referenced secret is set (values are never returned)",
                        },
                        **_TIMESTAMPS,
                    },
                ),
                "RunRequest": RUN_REQUEST_SCHEMA,
                "RunSummary": run_summary,
                "Run": {
                    "allOf": [
                        _ref("RunSummary"),
                        {"type": "object", "properties": {"results": {"type": "array", "items": _ref("TestResult")}}},
                    ]
                },
                "TestResult": test_result,
                "Validation": validation,
                "Report": {
                    "type": "object",
                    "properties": {
                        "report_format": {"const": "apitf-run-report"},
                        "report_version": {"type": "string"},
                        "generated_at": {"type": "string", "format": "date-time"},
                        "generator": {"type": "object"},
                        "run": _ref("RunSummary"),
                        "summary": {"type": "object"},
                        "results": {"type": "array", "items": _ref("TestResult")},
                    },
                },
            },
            "responses": ERRORS,
        },
    }
