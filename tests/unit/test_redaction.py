"""Redaction of secrets, tokens and cookies in text, URLs, headers, JSON and logs."""

import logging

import pytest

from app.services.redaction import REDACTED, RedactingLogFilter, Redactor, is_sensitive_key

SECRET = "sup3r-s3cret value/+="


@pytest.mark.parametrize(
    "key",
    [
        "Authorization",
        "Proxy-Authorization",
        "Cookie",
        "Set-Cookie",
        "X-API-Key",
        "apiKey",
        "api_key",
        "access_token",
        "accessToken",
        "refresh_token",
        "X-Auth-Token",
        "X-CSRF-Token",
        "password",
        "password_confirmation",
        "client_secret",
        "session",
        "sessionId",
        "jwt",
        "signature",
        "private_key",
    ],
)
def test_sensitive_keys(key):
    assert is_sensitive_key(key)


@pytest.mark.parametrize(
    "key",
    ["token_type", "Content-Type", "X-Total-Count", "WWW-Authenticate", "name", "price", "expires_in", "id"],
)
def test_non_sensitive_keys(key):
    assert not is_sensitive_key(key)


def test_extra_keys_from_configuration():
    assert is_sensitive_key("X-Tenant", extra_keys=["x-tenant"])
    assert not is_sensitive_key("X-Tenant")


def test_secret_values_are_scrubbed_in_all_encodings():
    redactor = Redactor([SECRET])
    text = f"raw={SECRET} url=sup3r-s3cret%20value%2F%2B%3D form=sup3r-s3cret+value%2F%2B%3D"
    result = redactor.text(text)
    assert "sup3r" not in result
    assert result.count(REDACTED) == 3


def test_short_secrets_only_match_exactly():
    redactor = Redactor(["abc"])
    assert redactor.text("abc") == REDACTED
    assert redactor.text("abcdef") == "abcdef"


def test_bearer_and_basic_credentials_in_free_text():
    redactor = Redactor()
    assert redactor.text("Authorization: Bearer eyJhbGciOi.payload.sig") == f"Authorization: Bearer {REDACTED}"
    assert redactor.text("basic dXNlcjpwYXNz") == f"basic {REDACTED}"


def test_sensitive_pairs_in_free_text():
    redactor = Redactor()
    assert redactor.text("login failed for password=hunter2") == f"login failed for password={REDACTED}"
    assert redactor.text('{"access_token": "abc.def", "ok": true}') == f'{{"access_token": "{REDACTED}", "ok": true}}'


def test_url_redaction():
    redactor = Redactor([SECRET])
    url = "https://user:pw@api.example.com/items?api_key=k123&page=2&token=t&q=keyboards"
    result = redactor.url(url)
    assert result == f"https://{REDACTED}@api.example.com/items?api_key={REDACTED}&page=2&token={REDACTED}&q=keyboards"


def test_url_path_secret_is_scrubbed():
    redactor = Redactor(["tok-123456"])
    assert (
        redactor.url("https://api.example.com/hooks/tok-123456/run") == f"https://api.example.com/hooks/{REDACTED}/run"
    )


def test_headers_keep_the_auth_scheme():
    redactor = Redactor()
    headers = {"Authorization": "Bearer abc", "Cookie": "a=1", "Accept": "application/json", "X-Api-Key": "k"}
    assert redactor.headers(headers) == {
        "Authorization": f"Bearer {REDACTED}",
        "Cookie": REDACTED,
        "Accept": "application/json",
        "X-Api-Key": REDACTED,
    }


def test_header_pairs_preserve_shape_and_duplicates():
    redactor = Redactor()
    pairs = [("Set-Cookie", "a=1"), ("Set-Cookie", "b=2"), ("Content-Type", "text/plain")]
    assert redactor.headers(pairs) == [
        ("Set-Cookie", REDACTED),
        ("Set-Cookie", REDACTED),
        ("Content-Type", "text/plain"),
    ]


def test_json_redaction_is_recursive():
    redactor = Redactor([SECRET])
    data = {
        "user": {"name": "demo", "password": "pw", "password_required": True},
        "access_token": "abc",
        "token_type": "Bearer",
        "items": [{"note": f"contains {SECRET}"}, {"api_key": None}],
        "credentials": {"user": "u", "pass": "p"},
    }
    assert redactor.json(data) == {
        "user": {"name": "demo", "password": REDACTED, "password_required": True},
        "access_token": REDACTED,
        "token_type": "Bearer",
        "items": [{"note": f"contains {REDACTED}"}, {"api_key": None}],
        "credentials": REDACTED,
    }


def test_log_filter_redacts_messages_and_arguments(caplog):
    logger = logging.getLogger("tests.redaction")
    log_filter = RedactingLogFilter(Redactor([SECRET]))
    logger.addFilter(log_filter)
    try:
        with caplog.at_level(logging.INFO, logger="tests.redaction"):
            logger.info("calling %s with %s", "https://x/?token=abc", SECRET)
    finally:
        logger.removeFilter(log_filter)
    assert caplog.messages == [f"calling https://x/?token={REDACTED} with {REDACTED}"]
