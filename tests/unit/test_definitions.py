"""Request validation for test cases, suites, environments and run requests."""

import pytest

from app.errors import ValidationError
from app.services.definitions import (
    validate_environment,
    validate_run_request,
    validate_suite,
    validate_test_case,
)
from tests.helpers import valid_test_case

LIMITS = {"max_timeout": 30.0, "default_timeout": 10.0}


def check(payload):
    return validate_test_case(payload, **LIMITS)


def errors_for(payload, validator=check):
    with pytest.raises(ValidationError) as info:
        validator(payload)
    return info.value


def fields(error):
    return {detail["field"] for detail in error.details}


# -- test cases ------------------------------------------------------------------


def test_minimal_test_case_is_normalized():
    data = check(valid_test_case(method="get", name="  Spaced  ", tags=["Smoke"]))
    assert data["method"] == "GET"
    assert data["name"] == "Spaced"
    assert data["tags"] == ["smoke"]
    assert data["timeout_seconds"] == 10.0
    assert data["follow_redirects"] is False
    assert data["headers"] == {} and data["query_params"] == {} and data["body"] is None


def test_read_only_fields_are_ignored():
    data = check(valid_test_case(id=7, created_at="x", updated_at="y", suite_ids=[1]))
    assert "id" not in data


def test_missing_required_fields_are_reported_individually():
    error = errors_for({"name": "x"})
    assert error.code == "INVALID_TEST_CASE"
    assert error.status_code == 422
    assert {"method", "url", "expected"} <= fields(error)
    assert all(detail["message"] == "This field is required" for detail in error.details)


def test_unknown_fields_are_rejected():
    error = errors_for(valid_test_case(colour="blue"))
    assert "colour" in error.details[0]["message"]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"method": "TRACE"}, "method"),
        ({"expected": {}}, "expected"),
        ({"expected": {"status_code": 99}}, "expected.status_code"),
        ({"expected": {"status_code": [200, 200]}}, "expected.status_code"),
        ({"expected": {"response_time_ms": 0}}, "expected.response_time_ms"),
        ({"expected": {"unknown_check": 1}}, "expected"),
        ({"timeout_seconds": -1}, "timeout_seconds"),
        ({"headers": {"X-Count": 3}}, "headers.X-Count"),
        ({"tags": ["has space"]}, "tags[0]"),
        ({"name": ""}, "name"),
    ],
)
def test_schema_level_errors(overrides, field):
    error = errors_for(valid_test_case(**overrides))
    assert field in fields(error), error.details


@pytest.mark.parametrize(
    ("overrides", "field", "message_part"),
    [
        ({"url": "api.example.com/x"}, "url", "must start with http"),
        ({"url": "ftp://api.example.com/x"}, "url", "must start with http"),
        ({"url": "https://user:pw@api.example.com/x"}, "url", "credentials"),
        ({"url": "https://api.example.com/a b"}, "url", "spaces"),
        ({"url": "{{base url}}/x"}, "url", "Malformed placeholder"),
        ({"headers": {"Host": "evil.example"}}, "headers.Host", "managed automatically"),
        ({"headers": {"X-Test": "a\r\nInjected: yes"}}, "headers.X-Test", "line breaks"),
        ({"headers": {"Bad Name": "x"}}, "headers.Bad Name", "invalid characters"),
        ({"body": {"name": "{{ bad-name }}"}}, "body", "Malformed placeholder"),
        ({"timeout_seconds": 60}, "timeout_seconds", "cannot exceed 30"),
        ({"expected": {"body_fields": {"a..b": 1}}}, "expected.body_fields.a..b", "Invalid JSON path"),
        ({"expected": {"body_fields": {"name": {"matches": "("}}}}, "expected.body_fields.name", "regular expression"),
        (
            {"expected": {"body_fields": {"n": {"exists": False, "type": "string"}}}},
            "expected.body_fields.n",
            "cannot be combined",
        ),
        ({"expected": {"headers": {"X-A": {"gt": "five"}}}}, "expected.headers.X-A.gt", "not of type 'number'"),
        ({"expected": {"json_schema": {"type": "nonsense"}}}, "expected.json_schema", "Not a valid JSON Schema"),
    ],
)
def test_semantic_errors(overrides, field, message_part):
    error = errors_for(valid_test_case(**overrides))
    matching = [detail for detail in error.details if detail["field"] == field]
    assert matching, error.details
    if message_part:
        assert message_part in matching[0]["message"]


def test_alternative_schemas_report_the_relevant_problem():
    error = errors_for(valid_test_case(expected={"status_code": 99}))
    assert error.details == [{"field": "expected.status_code", "message": "99 is less than the minimum of 100"}]
    error = errors_for(valid_test_case(expected={"status_code": [200, 99]}))
    assert error.details[0]["field"] == "expected.status_code[1]"


def test_url_templates_and_absolute_urls_are_accepted():
    assert check(valid_test_case(url="{{base_url}}/x"))["url"] == "{{base_url}}/x"
    assert check(valid_test_case(url="https://api.example.com/{{version}}/x"))["url"].startswith("https://")


def test_body_accepts_any_json_or_raw_text():
    assert check(valid_test_case(method="POST", body=[1, 2]))["body"] == [1, 2]
    assert check(valid_test_case(method="POST", body="{not json"))["body"] == "{not json"


def test_error_message_summarizes_the_first_problem():
    error = errors_for(valid_test_case(method="TRACE", url="nope"))
    assert error.message.startswith("Invalid test case: method:")


def test_non_object_payload_is_a_400():
    error = errors_for(["not", "an", "object"])
    assert error.status_code == 400 and error.code == "INVALID_PAYLOAD"


# -- suites and environments --------------------------------------------------------


def test_suite_validation():
    assert validate_suite({"name": "Smoke", "test_case_ids": [3, 1]}) == {
        "name": "Smoke",
        "description": "",
        "environment_id": None,
        "test_case_ids": [3, 1],
    }
    error = errors_for({"name": "x", "test_case_ids": [1, 1]}, validate_suite)
    assert error.code == "INVALID_SUITE"


def test_environment_is_normalized():
    data = validate_environment(
        {"name": "Staging", "base_url": "https://api.example.com/v1/", "variables": {"page": 2, "debug": True}}
    )
    assert data["base_url"] == "https://api.example.com/v1"
    assert data["variables"] == {"page": "2", "debug": "true"}


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"name": "x", "secret_refs": {"token": "AWS_SECRET_ACCESS_KEY"}}, "secret_refs.token"),
        ({"name": "x", "variables": {"base_url": "https://x"}}, "base_url"),
        ({"name": "x", "variables": {"t": "1"}, "secret_refs": {"t": "APITF_SECRET_T"}}, "secret_refs.t"),
        ({"name": "x", "base_url": "{{host}}/api"}, "base_url"),
        ({"name": "x", "base_url": "https://user:pw@example.com"}, "base_url"),
        ({"name": "x", "variables": {"bad-name": "1"}}, "variables"),
    ],
)
def test_environment_errors(payload, field):
    error = errors_for(payload, validate_environment)
    assert error.code == "INVALID_ENVIRONMENT"
    assert field in fields(error), error.details


# -- run requests -------------------------------------------------------------------


def run_request(payload):
    return validate_run_request(payload, **LIMITS)


@pytest.mark.parametrize("payload", [{}, {"suite_id": 1, "test_case_id": 2}, {"environment_id": 1}])
def test_run_request_needs_exactly_one_target(payload):
    error = errors_for(payload, run_request)
    assert error.code == "INVALID_RUN_REQUEST"


def test_inline_test_case_is_validated_and_named():
    data = run_request({"test_case": {"method": "GET", "url": "{{base_url}}/x", "expected": {"status_code": 200}}})
    assert data["test_case"]["name"] == "Ad-hoc request"
    error = errors_for({"test_case": {"method": "GET", "url": "x", "expected": {}}}, run_request)
    assert error.code == "INVALID_RUN_REQUEST"


# -- status classes and body_text ---------------------------------------------------


@pytest.mark.parametrize("status", ["2xx", [200, "3xx"], ["4xx", "5xx"]])
def test_status_classes_are_accepted(status):
    assert check(valid_test_case(expected={"status_code": status}))["expected"]["status_code"] == status


@pytest.mark.parametrize("status", ["2XX", "6xx", "200", "xx", ["2xx", "2xx"]])
def test_invalid_status_classes_are_rejected(status):
    assert "expected.status_code" in fields(errors_for(valid_test_case(expected={"status_code": status})))


def test_body_text_rules_are_validated():
    ok = check(valid_test_case(expected={"body_text": {"contains": "Google", "matches": "G.+e"}}))
    assert ok["expected"]["body_text"] == {"contains": "Google", "matches": "G.+e"}
    assert "expected.body_text" in fields(errors_for(valid_test_case(expected={"body_text": {}})))
    empty = errors_for(valid_test_case(expected={"body_text": {"contains": ""}}))
    assert "expected.body_text.contains" in fields(empty)
    assert "expected.body_text" in fields(errors_for(valid_test_case(expected={"body_text": {"starts_with": "a"}})))
    bad_regex = errors_for(valid_test_case(expected={"body_text": {"matches": "(unclosed"}}))
    assert "expected.body_text.matches" in fields(bad_regex)
