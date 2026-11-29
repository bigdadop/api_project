"""Website permissions and opt-in local ports (dashboard Settings + run policy)."""

import pytest

from app.errors import ValidationError
from app.services import site_permissions as permissions
from tests.helpers import CSRF_TOKEN


@pytest.fixture
def ctx(app):
    with app.app_context():
        yield app


# -- websites ---------------------------------------------------------------------------


def test_allowed_site_is_remembered_and_used_by_the_policy(ctx):
    permissions.allow_site("WWW.Google.com.")
    policy = permissions.build_policy(ctx.config)
    assert "www.google.com" in policy.describe()["allowed_hosts"]
    assert policy.check_url  # sanity
    # allowing again does not duplicate; allowing with subdomains upgrades the same entry
    permissions.allow_site("www.google.com")
    site = permissions.allow_site("www.google.com", include_subdomains=True)
    assert len(permissions.list_sites()) == 1 and site.include_subdomains
    assert site.rules() == ["www.google.com", "*.www.google.com"]


def test_site_with_a_custom_port(ctx):
    site = permissions.allow_site("api.example.com", 8443)
    assert site.rules() == ["api.example.com:8443"]
    assert permissions.allow_site("api.example.com", 443).port is None  # standard ports are implied


@pytest.mark.parametrize(
    "host, message",
    [
        ("", "Enter a website"),
        ("localhost", "Local addresses"),
        ("api.localhost", "Local addresses"),
        ("127.0.0.1", "Local addresses"),
        ("10.1.2.3", "private network"),
        ("169.254.169.254", "metadata"),
        ("metadata.google.internal", "metadata"),
        ("intranet", "not a valid public host"),
        ("bad_host.example.com", "not a valid public host"),
        ("*.example.com", "include subdomains"),
        ("exämple.com", "ASCII"),
    ],
)
def test_unsafe_or_invalid_sites_are_refused(ctx, host, message):
    with pytest.raises(ValidationError) as info:
        permissions.allow_site(host)
    assert message in info.value.message
    assert permissions.list_sites() == []


def test_public_ip_can_be_allowed_but_not_with_subdomains(ctx):
    assert permissions.allow_site("93.184.216.34").rules() == ["93.184.216.34"]
    with pytest.raises(ValidationError):
        permissions.allow_site("93.184.216.35", include_subdomains=True)


def test_removed_site_is_blocked_again(ctx):
    site = permissions.allow_site("api.example.com")
    permissions.remove_site(site.id)
    assert "api.example.com" not in permissions.build_policy(ctx.config).describe()["allowed_hosts"]


# -- local ports ------------------------------------------------------------------------


def test_local_ports_are_opt_in(ctx):
    assert permissions.build_policy(ctx.config).local_ports == frozenset()
    permissions.allow_local_port("3000", own_port=5050)
    permissions.allow_local_port(3000, own_port=5050)  # idempotent
    policy = permissions.build_policy(ctx.config)
    assert policy.local_ports == frozenset({3000})
    assert policy.check_url("http://localhost:3000/health").via_local_exception


@pytest.mark.parametrize(
    "port, message", [("abc", "port number"), (0, "between"), (70000, "between"), (5050, "own port")]
)
def test_invalid_local_ports_are_refused(ctx, port, message):
    with pytest.raises(ValidationError) as info:
        permissions.allow_local_port(port, own_port=5050)
    assert message in info.value.message


# -- Settings page ----------------------------------------------------------------------


def test_settings_page_lists_permissions(csrf_client, app):
    with app.app_context():
        permissions.allow_site("api.example.com", include_subdomains=True)
        permissions.allow_local_port(3000, own_port=5050)
    html = csrf_client.get("/settings").get_data(as_text=True)
    assert "api.example.com" in html and "and its subdomains" in html
    assert "localhost:3000" in html
    assert "Port 5050 (this framework) can never be added" in html


def test_settings_forms_add_and_remove(csrf_client, app):
    response = csrf_client.post(
        "/settings/sites", data={"csrf_token": CSRF_TOKEN, "host": "api.github.com", "include_subdomains": "1"}
    )
    assert response.status_code == 302 and response.headers["Location"].endswith("/settings#sites")
    assert "Tests may now call api.github.com and its subdomains." in csrf_client.get("/settings").get_data(
        as_text=True
    )
    csrf_client.post("/settings/local-ports", data={"csrf_token": CSRF_TOKEN, "port": "8000"})
    with app.app_context():
        site_id = permissions.list_sites()[0].id
        port_id = permissions.list_local_ports()[0].id
    csrf_client.post(f"/settings/sites/{site_id}/delete", data={"csrf_token": CSRF_TOKEN})
    csrf_client.post(f"/settings/local-ports/{port_id}/delete", data={"csrf_token": CSRF_TOKEN})
    with app.app_context():
        assert permissions.list_sites() == [] and permissions.list_local_ports() == []


def test_settings_form_errors_are_shown(csrf_client):
    csrf_client.post("/settings/local-ports", data={"csrf_token": CSRF_TOKEN, "port": "5050"})
    assert "own port" in csrf_client.get("/settings").get_data(as_text=True)


def test_settings_changes_require_csrf(client):
    assert client.post("/settings/sites", data={"host": "api.example.com"}).status_code == 400
    assert client.post("/settings/local-ports", data={"port": "3000"}).status_code == 400


def test_overview_shows_local_apis_and_links_to_settings(client):
    html = client.get("/").get_data(as_text=True)
    assert "Local APIs" in html and 'href="/settings"' in html
