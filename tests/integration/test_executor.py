"""Request executor against a real local HTTP server (the bundled mock API)."""

import socket

import pytest

from app.services.http_executor import (
    ExecutionError,
    ExecutionLimits,
    HttpRequestSpec,
    RequestExecutor,
    _redirected_request,
)
from app.services.target_policy import MockTarget, TargetPolicy
from tests.helpers import MOCK_TOKEN


@pytest.fixture
def executor(app, live_server):
    return RequestExecutor(TargetPolicy.from_config(app.config), ExecutionLimits(max_response_bytes=256 * 1024))


def run(executor, method, url, **kwargs):
    return executor.execute(HttpRequestSpec(method=method, url=url, **kwargs))


def failure(executor, method, url, **kwargs) -> ExecutionError:
    with pytest.raises(ExecutionError) as info:
        run(executor, method, url, **kwargs)
    return info.value


def test_get_captures_status_headers_json_and_timing(executor, mock_url):
    response = run(executor, "GET", f"{mock_url}/products/1")
    assert response.status_code == 200
    assert response.is_json and response.json["name"] == "Mechanical Keyboard"
    assert response.header("x-mock-version") == "1.0"
    assert 0 < response.elapsed_ms < 5000
    assert response.redirects == []


def test_post_sends_json_with_content_type(executor, mock_url):
    response = run(executor, "POST", f"{mock_url}/products", body={"name": "Lamp", "price": 10})
    assert response.status_code == 201
    assert response.header("Location") == "/mock/api/products/101"


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_put_and_patch(executor, mock_url, method):
    response = run(executor, method, f"{mock_url}/products/2", body={"name": "New", "price": 5})
    assert response.status_code == 200 and response.json["updated"] is True


def test_delete_returns_empty_body(executor, mock_url):
    response = run(executor, "DELETE", f"{mock_url}/products/4")
    assert response.status_code == 204
    assert response.body == b"" and not response.is_json


def test_query_params_headers_and_raw_body_are_sent(executor, mock_url):
    response = run(
        executor,
        "POST",
        f"{mock_url}/echo",
        headers={"X-Trace": "abc", "Authorization": f"Bearer {MOCK_TOKEN}"},
        query_params={"flag": True, "n": 3, "tag": ["a", "b"]},
        body="raw text body",
    )
    echoed = response.json
    assert echoed["query"] == {"flag": "true", "n": "3", "tag": ["a", "b"]}
    assert echoed["headers"]["X-Trace"] == "abc"
    assert echoed["headers"]["Content-Type"] == "text/plain; charset=utf-8"
    assert echoed["body_text"] == "raw text body"


def test_redirects_are_not_followed_by_default(executor, mock_url):
    response = run(executor, "GET", f"{mock_url}/redirect/internal")
    assert response.status_code == 302
    assert response.header("Location") == "/mock/api/products/1"


def test_redirects_are_followed_and_recorded_when_enabled(executor, mock_url):
    response = run(executor, "GET", f"{mock_url}/redirect/internal", follow_redirects=True)
    assert response.status_code == 200 and response.json["id"] == 1
    assert [hop.status_code for hop in response.redirects] == [302]
    assert response.url.endswith("/mock/api/products/1")


def test_redirect_to_cloud_metadata_is_blocked(executor, mock_url):
    error = failure(executor, "GET", f"{mock_url}/redirect/metadata", follow_redirects=True)
    assert error.code == "BLOCKED_DESTINATION"
    assert "169.254.169.254" in str(error)


def test_redirect_loop_stops_at_the_limit(executor, mock_url):
    error = failure(executor, "GET", f"{mock_url}/redirect/loop", follow_redirects=True)
    assert error.code == "TOO_MANY_REDIRECTS"


def test_declared_oversized_response_is_rejected(executor, mock_url):
    error = failure(executor, "GET", f"{mock_url}/large", query_params={"kb": 512})
    assert error.code == "RESPONSE_TOO_LARGE" and "declares" in str(error)


def test_streamed_oversized_response_is_cut_off(executor, mock_url):
    error = failure(executor, "GET", f"{mock_url}/large", query_params={"kb": 512, "stream": "true"})
    assert error.code == "RESPONSE_TOO_LARGE" and "exceeded" in str(error)


def test_response_within_limit_is_read_completely(executor, mock_url):
    response = run(executor, "GET", f"{mock_url}/large", query_params={"kb": 100, "stream": "true"})
    assert response.size_bytes == 100 * 1024


def test_timeout(executor, mock_url):
    error = failure(executor, "GET", f"{mock_url}/slow", query_params={"delay_ms": 1500}, timeout_seconds=0.3)
    assert error.code == "TIMEOUT"


def test_timeout_is_capped_by_configuration(app, live_server, mock_url):
    capped = RequestExecutor(TargetPolicy.from_config(app.config), ExecutionLimits(max_timeout_seconds=0.3))
    error = failure(capped, "GET", f"{mock_url}/slow", query_params={"delay_ms": 1500}, timeout_seconds=60)
    assert error.code == "TIMEOUT"


def test_blocked_destination_is_never_contacted(executor):
    error = failure(executor, "GET", "http://127.0.0.1:22/")
    assert error.code == "BLOCKED_DESTINATION"


def test_connection_refused_is_reported(app):
    with socket.socket() as sock:  # find a free local port, then leave it closed
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    policy = TargetPolicy(mock_target=MockTarget("127.0.0.1", port))
    error = failure(RequestExecutor(policy), "GET", f"http://127.0.0.1:{port}/mock/api/health")
    assert error.code == "CONNECTION_FAILED" and "connection refused" in str(error)


def test_invalid_url_is_rejected_before_sending(executor):
    assert failure(executor, "GET", "not a url").code == "INVALID_URL"


def test_environment_proxies_are_ignored(executor, mock_url, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # would break the request if used
    monkeypatch.setenv("NO_PROXY", "")
    assert run(executor, "GET", f"{mock_url}/health").status_code == 200


def test_dns_rebinding_is_caught_at_connect_time(app, live_server, monkeypatch):
    """The pre-check sees a public IP; the socket then connects to loopback."""
    port = app.config["PORT"]
    policy = TargetPolicy(
        allowed_hosts=[f"rebind.example:{port}"],
        resolver=lambda host, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))],
    )
    real_getaddrinfo = socket.getaddrinfo

    def rebinding_getaddrinfo(host, *args, **kwargs):
        if host == "rebind.example":
            return real_getaddrinfo("127.0.0.1", *args, **kwargs)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", rebinding_getaddrinfo)
    error = failure(RequestExecutor(policy), "GET", f"http://rebind.example:{port}/mock/api/health")
    assert error.code == "BLOCKED_DESTINATION"
    assert "DNS rebinding" in str(error)


def test_redirect_semantics_and_credential_stripping():
    headers = {"Authorization": "Bearer x", "Cookie": "a=1", "X-Api-Key": "k", "Accept": "*/*", "Content-Type": "a/b"}
    same = "https://api.example.com/a"
    # 303 turns any method into GET without a body; same origin keeps credentials.
    method, body, kept = _redirected_request(303, "POST", b"{}", headers, same, "https://api.example.com/b")
    assert (method, body) == ("GET", None)
    assert "Authorization" in kept and "Content-Type" not in kept
    # 307 preserves method and body; a different origin never receives credentials.
    method, body, stripped = _redirected_request(307, "PUT", b"{}", headers, same, "https://other.example.com/b")
    assert (method, body) == ("PUT", b"{}")
    assert set(stripped) == {"Accept", "Content-Type"}
