"""Validators: status, response time, headers, JSON body fields and JSON Schema."""

import pytest

from app.services.validators import (
    PathSyntaxError,
    check_body_field,
    check_body_text,
    check_header,
    check_json_schema,
    check_response_time,
    check_status_code,
    json_equal,
    parse_path,
    resolve_path,
    run_validations,
    schema_error,
)
from tests.helpers import make_response

PRODUCT = {
    "id": 1,
    "name": "Mechanical Keyboard",
    "price": 89.99,
    "in_stock": True,
    "tags": ["peripherals", "keyboards"],
    "dimensions": {"width": 44.5, "height": 3},
    "items": [{"sku": "A"}, {"sku": "B"}, {"sku": "C"}],
    "discount": None,
}


@pytest.fixture
def product_response():
    return make_response(
        200,
        headers=[
            ("Content-Type", "application/json; charset=utf-8"),
            ("X-Request-Id", "req-123"),
            ("Set-Cookie", "a=1"),
            ("Set-Cookie", "b=2"),
        ],
        json_body=PRODUCT,
    )


def field(path, rule, response):
    return check_body_field(path, rule, response)


# -- status code and timing -----------------------------------------------------


def test_status_code_match_and_mismatch():
    assert check_status_code(200, 200).passed
    outcome = check_status_code(200, 404)
    assert not outcome.passed
    assert outcome.message == "Expected status 200, got 404"
    assert (outcome.expected, outcome.actual) == (200, 404)


def test_status_code_list():
    assert check_status_code([200, 201], 201).passed
    assert "200 or 201" in check_status_code([200, 201], 500).message


def test_response_time_limit():
    assert check_response_time(500, 120.0).passed
    outcome = check_response_time(100, 250.4)
    assert not outcome.passed
    assert "exceeding the 100 ms limit" in outcome.message
    assert outcome.actual == 250.4


# -- headers -----------------------------------------------------------------------


def test_header_exact_match_is_case_insensitive_on_name(product_response):
    assert check_header("x-request-id", "req-123", product_response.header("x-request-id")).passed
    assert not check_header("X-Request-Id", "other", product_response.header("X-Request-Id")).passed


def test_header_matchers(product_response):
    content_type = product_response.header("Content-Type")
    assert check_header("Content-Type", {"contains": "json"}, content_type).passed
    assert check_header("Content-Type", {"matches": r"^application/json"}, content_type).passed
    assert check_header("X-Request-Id", {"exists": True}, "req-123").passed
    assert check_header("X-Missing", {"exists": False}, None).passed


def test_missing_header_fails(product_response):
    outcome = check_header("X-Missing", "value", product_response.header("X-Missing"))
    assert not outcome.passed
    assert outcome.message == "Header 'X-Missing' is missing"


def test_header_that_must_be_absent(product_response):
    outcome = check_header("X-Request-Id", {"exists": False}, product_response.header("X-Request-Id"))
    assert not outcome.passed
    assert "should be absent" in outcome.message


def test_repeated_headers_are_joined(product_response):
    assert product_response.header("set-cookie") == "a=1, b=2"


# -- JSON body fields -------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("id", 1),
        ("$.name", "Mechanical Keyboard"),
        ("dimensions.width", 44.5),
        ("dimensions.height", 3.0),  # 3 == 3.0 under JSON semantics
        ("items[1].sku", "B"),
        ("items[-1].sku", "C"),
        ("tags", ["peripherals", "keyboards"]),
        ("discount", None),
        ("price", {"type": "number", "gt": 50, "lte": 89.99}),
        ("id", {"type": "integer"}),
        ("id", {"type": "number"}),  # integers are numbers
        ("tags", {"contains": "keyboards", "length": 2}),
        ("name", {"contains": "Keyboard", "matches": "^Mech"}),
        ("dimensions", {"contains": "width"}),
        ("name", {"not_equals": "Mouse"}),
        ("id", {"one_of": [1, 2, 3]}),
        ("missing", {"exists": False}),
        ("dimensions", {"equals": {"width": 44.5, "height": 3}}),
        ("items", {"length": 3}),
    ],
)
def test_body_field_rules_that_pass(product_response, path, rule):
    outcome = field(path, rule, product_response)
    assert outcome.passed, outcome.message


@pytest.mark.parametrize(
    ("path", "rule", "message_part"),
    [
        ("id", 2, "expected 2, got 1"),
        ("in_stock", 1, "expected 1, got true"),  # booleans never equal numbers
        ("price", {"lt": 10}, "expected < 10"),
        ("name", {"type": "number"}, "expected type number, got string"),
        ("tags", {"length": 5}, "expected length 5, got 2"),
        ("missing.deep", "x", "is missing"),
        ("items[10].sku", "x", "is missing"),
        ("id", {"exists": False}, "should be absent"),
        ("name", {"matches": "^Wireless"}, "does not match"),
        ("id", {"one_of": [5, 6]}, "is not one of"),
        ("name", {"gt": 1}, "expected a number"),
    ],
)
def test_body_field_rules_that_fail(product_response, path, rule, message_part):
    outcome = field(path, rule, product_response)
    assert not outcome.passed
    assert message_part in outcome.message


def test_failed_field_reports_expected_and_actual(product_response):
    outcome = field("name", "Wireless Mouse", product_response)
    assert (outcome.expected, outcome.actual, outcome.target) == ("Wireless Mouse", "Mechanical Keyboard", "name")


def test_body_field_on_non_json_response():
    response = make_response(200, headers=[("Content-Type", "text/html")], text="<html></html>")
    outcome = field("id", 1, response)
    assert not outcome.passed
    assert "not JSON" in outcome.message


def test_object_literal_with_non_operator_keys_is_compared_literally():
    response = make_response(json_body={"meta": {"page": 1, "exists": True}})
    assert field("meta", {"page": 1, "exists": True}, response).passed


def test_json_equal_semantics():
    assert json_equal(1, 1.0)
    assert not json_equal(True, 1)
    assert not json_equal("1", 1)
    assert json_equal({"a": [1, {"b": None}]}, {"a": [1, {"b": None}]})
    assert not json_equal([1, 2], [2, 1])


def test_path_parsing():
    assert parse_path("data.items[0].name") == ["data", "items", 0, "name"]
    assert parse_path("$.id") == ["id"]
    assert parse_path("[2]") == [2]
    assert parse_path("$") == []
    assert resolve_path({"a": [1, 2]}, ["a", 1]) == (True, 2)
    assert resolve_path({"a": [1, 2]}, ["a", 5]) == (False, None)


@pytest.mark.parametrize("path", ["a..b", "items[x]", "a[0", "a]"])
def test_invalid_paths(path):
    with pytest.raises(PathSyntaxError):
        parse_path(path)


# -- JSON Schema -------------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "required": ["id", "name", "price"],
    "properties": {"id": {"type": "integer"}, "price": {"type": "number", "minimum": 0}},
}


def test_json_schema_pass(product_response):
    outcome = check_json_schema(SCHEMA, product_response)
    assert outcome.passed
    assert outcome.message == "Response matches the JSON Schema"


def test_json_schema_failure_lists_violations_with_paths():
    response = make_response(json_body={"id": "one", "price": -1})
    outcome = check_json_schema(SCHEMA, response)
    assert not outcome.passed
    assert "$.id: 'one' is not of type 'integer'" in outcome.actual
    assert any("'name' is a required property" in problem for problem in outcome.actual)
    assert outcome.message.startswith("3 schema violation(s)")


def test_json_schema_format_keywords_are_checked():
    schema = {"type": "object", "properties": {"email": {"type": "string", "format": "email"}}}
    assert not check_json_schema(schema, make_response(json_body={"email": "not-an-email"})).passed


def test_remote_schema_references_are_never_fetched(product_response):
    schema = {"$ref": "https://schemas.example.com/product.json"}
    outcome = check_json_schema(schema, product_response)
    assert not outcome.passed
    assert "remote $ref is disabled" in outcome.message


def test_local_schema_references_work(product_response):
    schema = {"$defs": {"id": {"type": "integer"}}, "properties": {"id": {"$ref": "#/$defs/id"}}}
    assert check_json_schema(schema, product_response).passed


def test_schema_error_detects_invalid_schemas():
    assert schema_error(SCHEMA) is None
    assert schema_error({"type": "nonsense"}) is not None
    assert schema_error({"required": "id"}) is not None


# -- aggregation -----------------------------------------------------------------


def test_run_validations_produces_one_outcome_per_check(product_response):
    expected = {
        "status_code": 200,
        "response_time_ms": 1000,
        "headers": {"X-Request-Id": "req-123", "X-Absent": {"exists": False}},
        "body_fields": {"id": 1, "name": "Wrong"},
        "json_schema": SCHEMA,
    }
    outcomes = run_validations(expected, product_response)
    assert [outcome.check for outcome in outcomes] == [
        "status_code",
        "response_time",
        "header",
        "header",
        "body_field",
        "body_field",
        "json_schema",
    ]
    assert [outcome.passed for outcome in outcomes] == [True, True, True, True, True, False, True]


# -- status classes ("2xx") ---------------------------------------------------------


@pytest.mark.parametrize(
    "expected, actual, passed",
    [
        ("2xx", 200, True),
        ("2xx", 204, True),
        ("2xx", 301, False),
        ("4xx", 404, True),
        ([200, "3xx"], 302, True),
        ([200, "3xx"], 404, False),
        (["5xx"], 503, True),
    ],
)
def test_status_classes(expected, actual, passed):
    outcome = check_status_code(expected, actual)
    assert outcome.passed is passed
    if not passed:
        assert "Expected status" in outcome.message


# -- body_text: search any text body, e.g. an HTML page ------------------------------

HTML = "<!doctype html><title>Google</title><body>Search the world's information</body>"


def html_response(text=HTML):
    return make_response(200, headers=[("Content-Type", "text/html; charset=utf-8")], text=text)


def test_body_text_contains_works_on_html():
    outcome = check_body_text("contains", "Google", html_response())
    assert outcome.passed and outcome.actual == "found" and outcome.check == "body_text"
    missing = check_body_text("contains", "Bing", html_response())
    assert not missing.passed and missing.actual == "not found"
    assert "does not contain" in missing.message


def test_body_text_not_contains():
    assert check_body_text("not_contains", "Error", html_response()).passed
    outcome = check_body_text("not_contains", "Google", html_response())
    assert not outcome.passed and "must not" in outcome.message


def test_body_text_matches_reports_the_match():
    outcome = check_body_text("matches", r"<title>(\w+)</title>", html_response())
    assert outcome.passed and "Google" in outcome.actual
    assert not check_body_text("matches", r"^\d+$", html_response()).passed


def test_body_text_matches_scans_only_the_first_10000_characters():
    late = "x" * 20_000 + "NEEDLE"
    outcome = check_body_text("matches", "NEEDLE", html_response(late))
    assert not outcome.passed and "first 10,000 characters" in outcome.message
    # "contains" searches the whole body
    assert check_body_text("contains", "NEEDLE", html_response(late)).passed


def test_body_text_on_binary_body_fails_clearly():
    response = make_response(200, headers=[("Content-Type", "image/png")], text="")
    response.is_text = False
    outcome = check_body_text("contains", "x", response)
    assert not outcome.passed and "binary" in outcome.message


def test_run_validations_includes_body_text_checks_in_a_fixed_order():
    expected = {"status_code": "2xx", "body_text": {"matches": "Goo+gle", "contains": "Google"}}
    outcomes = run_validations(expected, html_response())
    assert [(o.check, o.target) for o in outcomes] == [
        ("status_code", None),
        ("body_text", "contains"),
        ("body_text", "matches"),
    ]
    assert all(o.passed for o in outcomes)
