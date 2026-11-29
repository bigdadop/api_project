"""Dashboard pages and form workflows (server-rendered, CSRF protected)."""

import re

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import TestCase, TestSuite
from tests.helpers import CSRF_TOKEN

PAGES = [
    "/",
    "/test-cases",
    "/test-cases/new",
    "/suites",
    "/suites/new",
    "/environments",
    "/environments/new",
    "/run",
    "/runs",
    "/reports",
    "/api/docs",
    "/settings",
]


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_with_an_empty_database(client, page):
    response = client.get(page)
    assert response.status_code == 200
    assert response.mimetype == "text/html"


def test_empty_states_guide_the_user(client):
    assert "No test cases yet" in client.get("/test-cases").get_data(as_text=True)
    assert "No runs yet" in client.get("/runs").get_data(as_text=True)
    assert "Get started" in client.get("/").get_data(as_text=True)


def test_seeded_pages_render(client, seeded):
    for page in PAGES + ["/test-cases/1", "/test-cases/1/edit", "/suites/1", "/suites/1/edit", "/environments/1/edit"]:
        assert client.get(page).status_code == 200, page


def test_dashboard_never_uses_inline_scripts_or_external_assets(client, seeded):
    for page in ["/", "/test-cases/new", "/suites/1/edit", "/run", "/quick-test", "/settings"]:
        html = client.get(page).get_data(as_text=True)
        assert "<script>" not in html and 'style="' not in html
        assert not re.search(r'(src|href)="https?://', html), page


def test_missing_pages_render_html_404(client):
    response = client.get("/runs/12345")
    assert response.status_code == 404
    assert "Run 12345 was not found" in response.get_data(as_text=True)


def test_layout_applies_the_saved_theme_before_first_paint(client):
    html = client.get("/").get_data(as_text=True)
    head = html[: html.index("</head>")]
    # theme.js must run before the page is drawn, so it is in <head> and not deferred.
    assert '<script src="/static/js/theme.js"></script>' in head
    assert '<script src="/static/js/app.js" defer></script>' in head
    # The theme switch and the menu buttons exist, and the menu buttons point at the sidebar.
    assert "data-theme-toggle" in html
    assert html.count('aria-controls="sidebar"') == 2 and 'id="sidebar"' in html


def test_layout_assets_are_served(client):
    for asset in ["/static/js/theme.js", "/static/js/app.js", "/static/css/app.css"]:
        assert client.get(asset).status_code == 200, asset


@pytest.mark.parametrize("page", ["/", "/runs", "/no-such-page"])
def test_untrusted_host_header_gets_a_400_page_not_a_500(client, page):
    # Flask rejects the Host before it can build URLs, so the error page must not need url_for().
    response = client.get(page, headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert response.mimetype == "text/html"
    html = response.get_data(as_text=True)
    assert "Bad request" in html
    assert "<script>" not in html and 'style="' not in html


# -- CSRF -----------------------------------------------------------------------------


def test_forms_require_a_csrf_token(client):
    response = client.post("/test-cases/new", data={"name": "x"})
    assert response.status_code == 400
    assert "CSRF" in response.get_data(as_text=True)


def test_forms_embed_the_session_token(csrf_client):
    html = csrf_client.get("/test-cases/new").get_data(as_text=True)
    assert f'name="csrf_token" value="{CSRF_TOKEN}"' in html


# -- test cases -----------------------------------------------------------------------

FORM = {
    "csrf_token": CSRF_TOKEN,
    "name": "Dashboard test",
    "method": "POST",
    "url": "{{base_url}}/products",
    "tags": "smoke, ui",
    "timeout_seconds": "5",
    "headers": "Accept: application/json\nX-Trace: {{trace}}",
    "query_params": "a=1\na=2\nb=x",
    "body_mode": "json",
    "body": '{"name": "Lamp", "price": 3}',
    "expected_status_code": "201, 200",
    "expected_response_time_ms": "800",
    "expected_headers": '{"Location": {"exists": true}}',
    "expected_body_fields": '{"id": 101}',
    "expected_json_schema": "",
}


def test_create_test_case_through_the_form(app, csrf_client):
    response = csrf_client.post("/test-cases/new", data=FORM)
    assert response.status_code == 302
    with app.app_context():
        case = db.session.scalar(select(TestCase))
        assert case.headers == {"Accept": "application/json", "X-Trace": "{{trace}}"}
        assert case.query_params == {"a": ["1", "2"], "b": "x"}
        assert case.body == {"name": "Lamp", "price": 3}
        assert case.expected == {
            "status_code": [201, 200],
            "response_time_ms": 800,
            "headers": {"Location": {"exists": True}},
            "body_fields": {"id": 101},
        }
        assert case.tags == ["smoke", "ui"] and case.timeout_seconds == 5
        detail = response.headers["Location"]
    page = csrf_client.get(detail).get_data(as_text=True)
    assert "Test case &#39;Dashboard test&#39; created." in page


def test_form_accepts_status_classes(app, csrf_client):
    assert csrf_client.post("/test-cases/new", data=dict(FORM, expected_status_code="2xx, 404")).status_code == 302
    with app.app_context():
        assert db.session.scalar(select(TestCase)).expected["status_code"] == ["2xx", 404]


def test_form_errors_are_shown_next_to_fields_and_input_is_kept(csrf_client):
    data = dict(FORM, url="not-a-url", body="{broken", expected_status_code="abc")
    response = csrf_client.post("/test-cases/new", data=data)
    assert response.status_code == 422
    html = response.get_data(as_text=True)
    assert "The test case was not saved" in html
    assert "Invalid JSON" in html
    assert "Enter a status code" in html
    assert 'value="Dashboard test"' in html  # what the user typed is preserved


def test_service_validation_errors_map_to_fields(csrf_client):
    html = csrf_client.post("/test-cases/new", data=dict(FORM, url="ftp://example.com/x")).get_data(as_text=True)
    assert "must start with http:// or https://" in html

    no_checks = dict(FORM, expected_status_code="", expected_response_time_ms="")
    no_checks.update(expected_headers="", expected_body_fields="")
    html = csrf_client.post("/test-cases/new", data=no_checks).get_data(as_text=True)
    assert "Expectations: At least one entry is required" in html


def test_edit_duplicate_and_delete_test_case(app, csrf_client):
    location = csrf_client.post("/test-cases/new", data=FORM).headers["Location"]
    case_id = int(location.rstrip("/").split("/")[-1])

    edit_form = csrf_client.get(f"/test-cases/{case_id}/edit").get_data(as_text=True)
    assert "a=1\na=2\nb=x" in edit_form  # repeated query parameters round-trip

    response = csrf_client.post(
        f"/test-cases/{case_id}/edit", data=dict(FORM, name="Renamed", body_mode="text", body="raw")
    )
    assert response.status_code == 302
    copy_form = csrf_client.get(f"/test-cases/new?copy={case_id}").get_data(as_text=True)
    assert 'value="Renamed (copy)"' in copy_form

    assert csrf_client.post(f"/test-cases/{case_id}/delete", data={"csrf_token": CSRF_TOKEN}).status_code == 302
    with app.app_context():
        assert db.session.get(TestCase, case_id) is None


# -- environments and suites ------------------------------------------------------------


def test_environment_form_with_variables_and_secret_refs(csrf_client, client):
    data = {
        "csrf_token": CSRF_TOKEN,
        "name": "QA",
        "base_url": "https://qa.example.com/api/",
        "variables": "# comment\nproduct_id=7\n\ncategory=books",
        "secret_refs": "api_token=APITF_SECRET_QA_TOKEN",
    }
    assert csrf_client.post("/environments/new", data=data).status_code == 302
    html = csrf_client.get("/environments").get_data(as_text=True)
    assert "https://qa.example.com/api" in html and "APITF_SECRET_QA_TOKEN" in html and "missing" in html

    bad = csrf_client.post("/environments/new", data=dict(data, name="QA2", variables="no separator"))
    assert bad.status_code == 422
    assert "Line 1: use the format" in bad.get_data(as_text=True)

    duplicate = csrf_client.post("/environments/new", data=data)
    assert "already exists" in duplicate.get_data(as_text=True)


def test_suite_form_preserves_submitted_order(app, csrf_client, seeded):
    response = csrf_client.post(
        "/suites/new",
        data={"csrf_token": CSRF_TOKEN, "name": "Picked", "environment_id": "1", "test_case_ids": ["3", "1", "2"]},
    )
    assert response.status_code == 302
    with app.app_context():
        suite = db.session.scalar(select(TestSuite).where(TestSuite.name == "Picked"))
        assert [link.test_case_id for link in suite.links] == [3, 1, 2]
        assert suite.environment_id == 1


# -- running ------------------------------------------------------------------------------


def test_run_suite_from_the_dashboard(csrf_client, seeded):
    response = csrf_client.post("/run", data={"csrf_token": CSRF_TOKEN, "target": "suite", "suite_id": "2"})
    assert response.status_code == 302
    page = csrf_client.get(response.headers["Location"]).get_data(as_text=True)
    assert "finished: 8 passed, 0 failed, 0 error(s)" in page
    assert "Unknown product returns 404" in page
    assert "via dashboard" in page


def test_run_single_test_case_with_environment(csrf_client, seeded):
    data = {"csrf_token": CSRF_TOKEN, "target": "test_case", "test_case_id": "1", "environment_id": "1"}
    page = csrf_client.get(csrf_client.post("/run", data=data).headers["Location"]).get_data(as_text=True)
    assert "1 passed, 0 failed" in page


def test_run_errors_are_flashed(csrf_client):
    response = csrf_client.post("/run", data={"csrf_token": CSRF_TOKEN, "target": "suite", "suite_id": "77"})
    assert response.status_code == 302
    assert "/run?suite_id=77" in response.headers["Location"]
    assert "Suite 77 was not found" in csrf_client.get(response.headers["Location"]).get_data(as_text=True)


def test_history_filters_and_report_links(csrf_client, seeded):
    csrf_client.post("/run", data={"csrf_token": CSRF_TOKEN, "target": "suite", "suite_id": "3"})
    failed = csrf_client.get("/runs?status=failed").get_data(as_text=True)
    assert "Demo - Intentional failures" in failed
    assert "No matching runs" in csrf_client.get("/runs?status=passed").get_data(as_text=True)
    reports = csrf_client.get("/reports").get_data(as_text=True)
    assert "/api/v1/reports/1.html" in reports and "/api/v1/reports/1.json?download=1" in reports
