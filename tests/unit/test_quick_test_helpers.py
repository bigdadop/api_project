"""cURL import and JSON Schema inference used by the Quick test page."""

import pytest
from jsonschema import Draft202012Validator

from app.services.curl_import import CurlImportError, looks_like_curl, parse_curl
from app.services.schema_infer import infer_schema

# -- cURL import ------------------------------------------------------------------------


def test_simple_get():
    request = parse_curl("curl https://api.example.com/products/1")
    assert (request.method, request.url, request.body) == ("GET", "https://api.example.com/products/1", None)


def test_browser_style_copy_as_curl_with_continuations():
    text = """curl 'https://api.example.com/items' \\
      -H 'accept: application/json' \\
      -H 'authorization: Bearer abc.def' \\
      --data-raw '{"name":"Lamp"}' \\
      --compressed"""
    request = parse_curl(text)
    assert request.method == "POST"  # data implies POST
    assert request.headers == {"accept": "application/json", "authorization": "Bearer abc.def"}
    assert request.body == '{"name":"Lamp"}'
    assert request.warnings == []


def test_explicit_method_json_flag_and_attached_values():
    request = parse_curl("curl -XPUT --json '{\"a\":1}' -H'X-Trace: 7' https://api.example.com/a")
    assert request.method == "PUT"
    assert request.headers["Content-Type"] == "application/json" and request.headers["X-Trace"] == "7"
    assert request.body == '{"a":1}'


def test_get_flag_moves_data_into_query_params():
    request = parse_curl("curl -G https://api.example.com/search -d q=lamp -d tag=a -d tag=b")
    assert request.method == "GET" and request.body is None
    assert request.query_params == {"q": "lamp", "tag": ["a", "b"]}


def test_basic_auth_becomes_one_time_credentials():
    from_flag = parse_curl("curl -u alice:s3cret https://x.example")
    assert (from_flag.basic_user, from_flag.basic_password) == ("alice", "s3cret")
    request = parse_curl("curl -H 'Authorization: Basic YWxpY2U6czNjcmV0' https://x.example")
    assert (request.basic_user, request.basic_password) == ("alice", "s3cret")
    assert "Authorization" not in request.headers


def test_location_and_unknown_options():
    request = parse_curl("curl -L -k --frobnicate https://x.example")
    assert request.follow_redirects
    assert any("--insecure" in w for w in request.warnings)
    assert any("--frobnicate" in w for w in request.warnings)


def test_url_without_scheme_gets_http_like_curl():
    assert parse_curl("curl example.com").url == "http://example.com"


@pytest.mark.parametrize(
    "text, message",
    [("wget https://x", "does not start"), ("curl -H", "needs a value"), ("curl -s", "no URL"), ("curl 'open", "")],
)
def test_invalid_commands(text, message):
    with pytest.raises(CurlImportError) as info:
        parse_curl(text)
    assert message in str(info.value)


def test_looks_like_curl():
    assert looks_like_curl("  curl https://x") and looks_like_curl("curl.exe https://x")
    assert not looks_like_curl("https://x") and not looks_like_curl("curling")


# -- JSON Schema inference --------------------------------------------------------------


def test_schema_describes_shape_and_accepts_the_sample():
    sample = {
        "id": 1,
        "name": "Lamp",
        "price": 9.5,
        "in_stock": True,
        "discount": None,
        "tags": ["a", "b"],
        "variants": [{"sku": "A", "size": 1}, {"sku": "B"}],
    }
    schema = infer_schema(sample)
    Draft202012Validator.check_schema(schema)
    assert Draft202012Validator(schema).is_valid(sample)
    assert schema["required"] == list(sample)
    assert schema["properties"]["id"] == {"type": "integer"}
    variants = schema["properties"]["variants"]["items"]
    assert variants["required"] == ["sku"]  # "size" is missing in one item
    assert not Draft202012Validator(schema).is_valid({**sample, "id": "1"})


def test_mixed_array_types():
    assert infer_schema([1, 2.5]) == {"type": "array", "items": {"type": "number"}}
    schema = infer_schema([1, "a"])
    assert schema["items"] == {"anyOf": [{"type": "integer"}, {"type": "string"}]}
    assert infer_schema([]) == {"type": "array"}
