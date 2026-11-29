"""Quick test page: paste a URL or cURL, choose checks, run, allow new sites once.

Every request goes to the bundled mock API on a local port; nothing here uses
the internet (a site that must not be contacted gets a failing DNS stub).
"""

import json
import socket

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import AllowedSite, TestCase, TestRun
from app.services import target_policy
from tests.helpers import CSRF_TOKEN


def form(url, **overrides):
    data = {
        "csrf_token": CSRF_TOKEN,
        "source": "full",
        "action": "run",
        "method": "GET",
        "url": url,
        "check_status": "on",
        "status": "2xx",
        "follow_redirects": "on",
        "timeout_seconds": "10",
        "repeat": "1",
        "body_mode": "none",
        "auth_type": "none",
    }
    data.update(overrides)
    return data


def runs(app):
    with app.app_context():
        return list(db.session.scalars(select(TestRun)))


def test_page_renders_and_is_the_first_menu_item(client):
    html = client.get("/quick-test").get_data(as_text=True)
    assert "Quick test" in html and 'name="url"' in html
    nav = html[html.index('aria-label="Main"') :]
    assert nav.index("/quick-test") < nav.index('href="/"')


def test_run_shows_the_result_and_keeps_it_in_history(app, csrf_client, mock_url):
    response = csrf_client.post("/quick-test", data=form(f"{mock_url}/health", check_contains="on", contains_text="ok"))
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "badge-passed" in html and "Body contains" in html
    assert 'name="last_run_id" value="1"' in html
    [run] = runs(app)
    assert (run.kind, run.trigger, run.status) == ("adhoc", "dashboard", "passed")
    assert run.target_name.startswith("Quick test: GET 127.0.0.1/mock/api/health")


def test_overview_bar_runs_with_default_checks(app, csrf_client, mock_url):
    assert "Test any API" in csrf_client.get("/").get_data(as_text=True)
    response = csrf_client.post(
        "/quick-test", data={"csrf_token": CSRF_TOKEN, "method": "GET", "url": f"{mock_url}/health"}
    )
    assert response.status_code == 200
    with app.app_context():
        [run] = db.session.scalars(select(TestRun)).all()
        assert [c["check"] for c in run.results[0].validations] == ["status_code", "response_time"]


def test_missing_checks_and_bad_values_are_shown_next_to_the_fields(app, csrf_client, mock_url):
    response = csrf_client.post("/quick-test", data=form(f"{mock_url}/health", check_status="", status=""))
    assert response.status_code == 422 and "Choose at least one thing to check" in response.get_data(as_text=True)
    response = csrf_client.post("/quick-test", data=form(f"{mock_url}/health", status="2xz"))
    assert response.status_code == 422 and "Enter a status such as 200" in response.get_data(as_text=True)
    assert runs(app) == []


def test_preset_fills_the_checks_without_running(app, csrf_client, mock_url):
    html = csrf_client.post("/quick-test", data=form(f"{mock_url}/health", action="preset:security")).get_data(
        as_text=True
    )
    assert 'name="check_security" value="on" checked' in html
    assert 'name="check_time" value="on" checked' not in html
    assert f"{mock_url}/health" in html  # the URL is kept
    assert runs(app) == []


def test_curl_command_is_imported_for_review(app, csrf_client):
    curl = (
        "curl -X POST 'https://api.example.com/items' -H 'Accept: application/json' --data-raw '{\"a\": 1}' -u bob:pw"
    )
    html = csrf_client.post("/quick-test", data=form(curl)).get_data(as_text=True)
    assert "Imported from cURL" in html
    assert 'value="https://api.example.com/items"' not in html  # the URL box is a textarea
    assert "https://api.example.com/items</textarea>" in html
    assert "<option selected>POST</option>" in html and "Accept: application/json" in html
    assert 'value="bob"' in html
    assert runs(app) == []  # nothing is sent until the user presses Run again


def test_new_site_asks_once_then_is_remembered(app, csrf_client, monkeypatch):
    def no_dns(host, port):
        raise socket.gaierror("no network in tests")

    monkeypatch.setattr(target_policy, "_system_resolver", no_dns)
    url = "https://api.example.org/status"
    html = csrf_client.post("/quick-test", data=form(url)).get_data(as_text=True)
    assert 'Allow <span class="mono">api.example.org</span>?' in html
    assert 'name="allow_host" value="api.example.org"' in html

    html = csrf_client.post(
        "/quick-test", data=form(url, action="allow", allow_host="api.example.org", allow_port="")
    ).get_data(as_text=True)
    with app.app_context():
        assert [s.host for s in db.session.scalars(select(AllowedSite))] == ["api.example.org"]
    # The rerun passed the permission check and only failed at the (stubbed) DNS lookup.
    assert "DNS_RESOLUTION_FAILED" in html and "Allow <span" not in html


def test_allow_action_refuses_unsafe_hosts(app, csrf_client):
    response = csrf_client.post("/quick-test", data=form("https://x.example", action="allow", allow_host="localhost"))
    assert response.status_code == 422 and "Local addresses" in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(select(AllowedSite)) is None


def test_local_api_hint_when_a_local_port_is_blocked(csrf_client):
    html = csrf_client.post("/quick-test", data=form("http://localhost:3000/health")).get_data(as_text=True)
    assert "Local APIs are blocked by default" in html and "allow port 3000" in html


def test_redirects_are_followed_and_the_chain_is_shown(csrf_client, mock_url):
    html = csrf_client.post("/quick-test", data=form(f"{mock_url}/redirect/internal")).get_data(as_text=True)
    assert "badge-passed" in html
    assert "Redirect chain" in html and "final URL" in html
    assert "/mock/api/products/1" in html


def test_one_time_credentials_are_redacted_and_never_saved(app, csrf_client, mock_url):
    secret = "one-time-secret-9f2c"
    data = form(f"{mock_url}/health", auth_type="header", auth_header_name="X-Custom", auth_header_value=secret)
    html = csrf_client.post("/quick-test", data=data).get_data(as_text=True)
    with app.app_context():
        stored = json.dumps([r.to_dict() for run in db.session.scalars(select(TestRun)) for r in run.results])
    assert secret not in stored and "[REDACTED]" in stored
    assert secret not in html.split("</form>", 1)[1]  # the result part of the page

    response = csrf_client.post("/quick-test", data=dict(data, action="save", save_name="Health via quick test"))
    assert response.status_code == 302
    with app.app_context():
        case = db.session.scalar(select(TestCase))
        assert case.name == "Health via quick test" and "X-Custom" not in case.headers
    assert "one-time credentials were not saved" in csrf_client.get(response.headers["Location"]).get_data(as_text=True)


def test_schema_is_generated_from_the_last_response(csrf_client, mock_url):
    html = csrf_client.post("/quick-test", data=form(f"{mock_url}/products/1")).get_data(as_text=True)
    run_id = html.split('name="last_run_id" value="', 1)[1].split('"', 1)[0]
    html = csrf_client.post(
        "/quick-test", data=form(f"{mock_url}/products/1", action="schema", last_run_id=run_id)
    ).get_data(as_text=True)
    assert "Schema generated from the last response" in html
    assert 'name="check_schema" value="on" checked' in html and "&#34;required&#34;" in html


def test_speed_test_repeats_and_reports_timing(app, csrf_client, mock_url):
    html = csrf_client.post("/quick-test", data=form(f"{mock_url}/health", repeat="3")).get_data(as_text=True)
    assert "Fastest" in html and "Slowest" in html
    [run] = runs(app)
    assert run.total == 3 and run.passed == 3


@pytest.mark.parametrize("action", ["run", "preset:quick", "allow", "save", "schema"])
def test_every_action_requires_csrf(client, action):
    assert client.post("/quick-test", data={"action": action, "url": "https://x.example"}).status_code == 400
