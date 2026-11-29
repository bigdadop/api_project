"""REST API: CRUD, validation errors, runs, reports, OpenAPI and HTTP-level protections."""

import re

import pytest
from jsonschema import Draft202012Validator

from tests.helpers import valid_test_case


def post(client, url, payload):
    return client.post(url, json=payload)


def create_case(client, **overrides):
    response = post(client, "/api/v1/test-cases", valid_test_case(**overrides))
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def error_of(response):
    body = response.get_json()
    assert set(body) == {"error"}, body
    return body["error"]


# -- health and documentation -------------------------------------------------------


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert body["service"] == "api-testing-framework"


def test_openapi_documents_every_api_route(app, client):
    spec = client.get("/api/v1/openapi.json").get_json()
    assert spec["openapi"] == "3.1.0"
    documented = {(path, method) for path, item in spec["paths"].items() for method in item if method != "parameters"}
    implemented = set()
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith("/api/v1/"):
            path = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", rule.rule.removeprefix("/api/v1"))
            implemented |= {(path, method.lower()) for method in rule.methods - {"HEAD", "OPTIONS"}}
    assert implemented == documented


def test_openapi_component_schemas_are_valid_json_schemas(client):
    spec = client.get("/api/v1/openapi.json").get_json()
    for name in ("TestCaseInput", "SuiteInput", "EnvironmentInput", "RunRequest", "Matcher", "Expectations"):
        Draft202012Validator.check_schema(spec["components"]["schemas"][name])


def test_api_docs_page_uses_local_assets(client):
    html = client.get("/api/docs").get_data(as_text=True)
    assert "/static/vendor/swagger-ui/swagger-ui-bundle.js" in html
    assert "http://" not in html.replace("http://localhost", "") and "https://" not in html  # no CDN


# -- test cases ---------------------------------------------------------------------


def test_test_case_crud(client):
    created = create_case(client, name="Product", tags=["smoke"])
    case_id = created["id"]
    assert created["method"] == "GET" and created["timeout_seconds"] == 10.0

    response = client.get(f"/api/v1/test-cases/{case_id}")
    assert response.status_code == 200 and response.get_json()["name"] == "Product"

    updated = client.put(f"/api/v1/test-cases/{case_id}", json=valid_test_case(name="Renamed", method="DELETE"))
    assert updated.status_code == 200
    assert updated.get_json()["method"] == "DELETE"

    assert client.delete(f"/api/v1/test-cases/{case_id}").status_code == 204
    assert client.get(f"/api/v1/test-cases/{case_id}").status_code == 404


def test_create_returns_location_header(client):
    response = post(client, "/api/v1/test-cases", valid_test_case())
    assert response.headers["Location"].endswith(f"/api/v1/test-cases/{response.get_json()['id']}")


def test_put_accepts_the_object_returned_by_get(client):
    created = create_case(client)
    created["description"] = "round trip"
    response = client.put(f"/api/v1/test-cases/{created['id']}", json=created)
    assert response.status_code == 200 and response.get_json()["description"] == "round trip"


def test_list_filters(client):
    create_case(client, name="Alpha", tags=["smoke"], url="https://api.example.com/alpha")
    create_case(client, name="Beta", method="POST", tags=["negative"])
    names = lambda query: [item["name"] for item in client.get(f"/api/v1/test-cases{query}").get_json()["items"]]  # noqa: E731
    assert names("") == ["Alpha", "Beta"]
    assert names("?tag=smoke") == ["Alpha"]
    assert names("?method=post") == ["Beta"]
    assert names("?q=alpha") == ["Alpha"]
    assert client.get("/api/v1/test-cases").get_json()["total"] == 2


def test_duplicate_names_conflict(client):
    create_case(client, name="Unique")
    response = post(client, "/api/v1/test-cases", valid_test_case(name="unique"))
    assert response.status_code == 409
    assert error_of(response)["code"] == "DUPLICATE_NAME"


def test_validation_error_format(client):
    response = post(client, "/api/v1/test-cases", {"name": "x", "method": "TRACE", "url": "x", "expected": {}})
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "INVALID_TEST_CASE"
    assert error["message"].startswith("Invalid test case:")
    assert {"field", "message"} == set(error["details"][0])


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"data": "name=x", "content_type": "application/x-www-form-urlencoded"}, 415, "UNSUPPORTED_MEDIA_TYPE"),
        ({"data": "{bad json", "content_type": "application/json"}, 400, "INVALID_JSON"),
        ({"json": ["not", "an", "object"]}, 400, "INVALID_PAYLOAD"),
    ],
)
def test_malformed_requests(client, kwargs, status, code):
    response = client.post("/api/v1/test-cases", **kwargs)
    assert response.status_code == status
    assert error_of(response)["code"] == code


def test_unknown_routes_and_methods_return_json_errors(client):
    assert error_of(client.get("/api/v1/nope"))["code"] == "NOT_FOUND"
    response = client.patch("/api/v1/test-cases")
    assert response.status_code == 405 and error_of(response)["code"] == "METHOD_NOT_ALLOWED"
    assert error_of(client.get("/api/v1/suites/999"))["message"] == "Suite 999 was not found"


def test_oversized_request_body_is_rejected(client):
    response = client.post("/api/v1/test-cases", data="x" * (1024 * 1024 + 1), content_type="application/json")
    assert response.status_code == 413
    assert error_of(response)["code"] == "PAYLOAD_TOO_LARGE"


# -- suites and environments ---------------------------------------------------------


def test_suite_keeps_order_and_follows_test_case_deletion(client):
    first, second, third = (create_case(client, name=f"Case {n}")["id"] for n in (1, 2, 3))
    response = post(client, "/api/v1/suites", {"name": "Ordered", "test_case_ids": [third, first, second]})
    assert response.status_code == 201
    suite = response.get_json()
    assert suite["test_case_ids"] == [third, first, second]

    reordered = client.put(f"/api/v1/suites/{suite['id']}", json={"name": "Ordered", "test_case_ids": [first, third]})
    assert reordered.get_json()["test_case_ids"] == [first, third]

    client.delete(f"/api/v1/test-cases/{first}")
    assert client.get(f"/api/v1/suites/{suite['id']}").get_json()["test_case_ids"] == [third]


def test_suite_rejects_unknown_references(client):
    response = post(client, "/api/v1/suites", {"name": "Bad", "test_case_ids": [404]})
    assert response.status_code == 422 and error_of(response)["code"] == "INVALID_SUITE"
    response = post(client, "/api/v1/suites", {"name": "Bad", "environment_id": 404})
    assert response.status_code == 422


def test_deleting_a_suite_keeps_its_test_cases(client):
    case_id = create_case(client)["id"]
    suite_id = post(client, "/api/v1/suites", {"name": "S", "test_case_ids": [case_id]}).get_json()["id"]
    assert client.delete(f"/api/v1/suites/{suite_id}").status_code == 204
    assert client.get(f"/api/v1/test-cases/{case_id}").status_code == 200


def test_environment_secrets_are_never_returned(client, monkeypatch):
    monkeypatch.setenv("APITF_SECRET_STAGING_TOKEN", "very-secret-value")
    payload = {
        "name": "Staging",
        "base_url": "https://staging.example.com",
        "variables": {"page": "1"},
        "secret_refs": {"token": "APITF_SECRET_STAGING_TOKEN", "other": "APITF_SECRET_NOT_SET"},
    }
    response = post(client, "/api/v1/environments", payload)
    assert response.status_code == 201
    body = response.get_json()
    assert body["secrets_configured"] == {"token": True, "other": False}
    for url in ("/api/v1/environments", f"/api/v1/environments/{body['id']}"):
        assert "very-secret-value" not in client.get(url).get_data(as_text=True)


def test_environment_rejects_arbitrary_process_variables(client):
    response = post(client, "/api/v1/environments", {"name": "x", "secret_refs": {"key": "AWS_SECRET_ACCESS_KEY"}})
    assert response.status_code == 422 and error_of(response)["code"] == "INVALID_ENVIRONMENT"


def test_deleting_an_environment_clears_suite_defaults(client):
    env_id = post(client, "/api/v1/environments", {"name": "E", "base_url": "https://x.example.com"}).get_json()["id"]
    suite_id = post(client, "/api/v1/suites", {"name": "S", "environment_id": env_id}).get_json()["id"]
    assert client.delete(f"/api/v1/environments/{env_id}").status_code == 204
    assert client.get(f"/api/v1/suites/{suite_id}").get_json()["environment_id"] is None


# -- runs and reports -----------------------------------------------------------------


@pytest.fixture
def mock_environment(client, mock_url):
    response = post(client, "/api/v1/environments", {"name": "Mock", "base_url": mock_url})
    return response.get_json()["id"]


def test_run_saved_test_case(client, mock_environment):
    case_id = create_case(client, expected={"status_code": 200, "body_fields": {"id": 1}})["id"]
    response = post(client, "/api/v1/runs", {"test_case_id": case_id, "environment_id": mock_environment})
    assert response.status_code == 201
    run = response.get_json()
    assert response.headers["Location"].endswith(f"/api/v1/runs/{run['id']}")
    assert (run["status"], run["kind"], run["total"], run["passed"]) == ("passed", "test_case", 1, 1)
    result = run["results"][0]
    assert result["status_code"] == 200 and result["url"].endswith("/mock/api/products/1")
    assert [check["passed"] for check in result["validations"]] == [True, True]


def test_run_ad_hoc_definition(client, mock_environment):
    payload = {
        "environment_id": mock_environment,
        "test_case": {"method": "GET", "url": "{{base_url}}/products/9999", "expected": {"status_code": 200}},
    }
    run = post(client, "/api/v1/runs", payload).get_json()
    assert (run["status"], run["kind"], run["failed"]) == ("failed", "adhoc", 1)
    check = run["results"][0]["validations"][0]
    assert (check["expected"], check["actual"], check["message"]) == (200, 404, "Expected status 200, got 404")


def test_run_with_status_class_and_body_text_checks(client, mock_environment):
    payload = {
        "environment_id": mock_environment,
        "test_case": {
            "method": "GET",
            "url": "{{base_url}}/health",
            "expected": {"status_code": "2xx", "body_text": {"contains": "ok", "not_contains": "Traceback"}},
        },
    }
    run = post(client, "/api/v1/runs", payload).get_json()
    assert run["status"] == "passed", run["results"][0]["summary"]
    checks = run["results"][0]["validations"]
    assert [(c["check"], c["target"], c["passed"]) for c in checks] == [
        ("status_code", None, True),
        ("body_text", "contains", True),
        ("body_text", "not_contains", True),
    ]


def test_blocked_site_is_reported_so_it_can_be_allowed(client):
    payload = {
        "test_case": {
            "method": "GET",
            "url": "https://www.example.com/?token=abc12345",
            "expected": {"status_code": 200},
        }
    }
    result = post(client, "/api/v1/runs", payload).get_json()["results"][0]
    assert (result["status"], result["error_code"]) == ("error", "HOST_NOT_ALLOWED")
    blocked = result["request"]["blocked_destination"]
    assert (blocked["host"], blocked["port"], blocked["after_redirects"]) == ("www.example.com", 443, 0)
    assert "abc12345" not in blocked["url"]  # stored URLs are redacted like everything else


def test_run_suite_and_history(client, mock_environment):
    ok = create_case(client, name="ok")["id"]
    bad = create_case(client, name="bad", expected={"status_code": 201})["id"]
    suite_id = post(
        client, "/api/v1/suites", {"name": "S", "environment_id": mock_environment, "test_case_ids": [ok, bad]}
    ).get_json()["id"]
    run = post(client, "/api/v1/runs", {"suite_id": suite_id}).get_json()
    assert (run["status"], run["passed"], run["failed"], run["environment_name"]) == ("failed", 1, 1, "Mock")

    history = client.get("/api/v1/runs").get_json()
    assert history["total"] == 1 and history["items"][0]["id"] == run["id"]
    assert "results" not in history["items"][0]
    assert client.get("/api/v1/runs?status=passed").get_json()["total"] == 0
    assert client.get(f"/api/v1/runs?suite_id={suite_id}&limit=1").get_json()["limit"] == 1
    detail = client.get(f"/api/v1/runs/{run['id']}").get_json()
    assert [result["test_case_name"] for result in detail["results"]] == ["ok", "bad"]


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({}, "INVALID_RUN_REQUEST"),
        ({"suite_id": 1, "test_case_id": 1}, "INVALID_RUN_REQUEST"),
        ({"suite_id": 999}, "INVALID_RUN_REQUEST"),
        ({"test_case_id": 999}, "INVALID_RUN_REQUEST"),
        ({"test_case_id": "1"}, "INVALID_RUN_REQUEST"),
    ],
)
def test_invalid_run_requests(client, payload, code):
    response = post(client, "/api/v1/runs", payload)
    assert response.status_code == 422
    assert error_of(response)["code"] == code


def test_empty_suite_cannot_run(client):
    suite_id = post(client, "/api/v1/suites", {"name": "Empty"}).get_json()["id"]
    response = post(client, "/api/v1/runs", {"suite_id": suite_id})
    assert response.status_code == 422 and error_of(response)["code"] == "EMPTY_SUITE"


@pytest.mark.parametrize("query", ["?status=bogus", "?limit=0", "?limit=abc", "?kind=x"])
def test_invalid_history_queries(client, query):
    response = client.get(f"/api/v1/runs{query}")
    assert response.status_code == 400 and error_of(response)["code"] == "INVALID_QUERY"


def test_reports(client, mock_environment):
    case_id = create_case(client)["id"]
    run_id = post(client, "/api/v1/runs", {"test_case_id": case_id, "environment_id": mock_environment}).get_json()[
        "id"
    ]

    json_report = client.get(f"/api/v1/reports/{run_id}.json")
    assert json_report.status_code == 200 and json_report.mimetype == "application/json"
    assert json_report.get_json()["report_format"] == "apitf-run-report"
    assert "Content-Disposition" not in json_report.headers

    html_report = client.get(f"/api/v1/reports/{run_id}.html?download=1")
    assert html_report.mimetype == "text/html"
    assert html_report.headers["Content-Disposition"] == f'attachment; filename="run-{run_id}.html"'
    assert "default-src 'none'" in html_report.headers["Content-Security-Policy"]

    assert error_of(client.get("/api/v1/reports/999.json"))["code"] == "NOT_FOUND"


# -- protections for the app itself ------------------------------------------------------


def test_untrusted_host_header_is_rejected(client):
    """Defends against DNS rebinding of the local app by a malicious website."""
    assert client.get("/api/v1/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "127.0.0.1:5050"}).status_code == 200


def test_cross_site_form_posts_cannot_reach_the_json_api(client):
    response = client.post("/api/v1/runs", data={"suite_id": "1"})  # what an HTML form on another site can send
    assert response.status_code == 415


def test_security_headers(client):
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in response.headers["Content-Security-Policy"]
