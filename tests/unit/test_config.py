"""Configuration parsing from APITF_* environment variables."""

import pytest

from app.config import ConfigError, build_config, mock_api_base_url


def test_safe_defaults():
    config = build_config({})
    assert config["HOST"] == "127.0.0.1"
    assert config["PORT"] == 5050
    assert config["ALLOW_NON_LOCAL_BIND"] is False
    assert config["ALLOWED_TARGET_HOSTS"] == []
    assert config["MOCK_API_ENABLED"] is True
    assert config["MAX_REDIRECTS"] == 5
    assert config["TRUSTED_HOSTS"] == ["127.0.0.1", "localhost"]
    assert len(config["SECRET_KEY"]) == 64  # random per process when not configured


def test_values_are_parsed():
    config = build_config(
        {
            "APITF_PORT": "8080",
            "APITF_ALLOWED_TARGET_HOSTS": " api.example.com , *.example.org ,, ",
            "APITF_MOCK_API_ENABLED": "no",
            "APITF_MAX_TIMEOUT_SECONDS": "12.5",
            "APITF_SECRET_KEY": "configured",
        }
    )
    assert config["PORT"] == 8080
    assert config["ALLOWED_TARGET_HOSTS"] == ["api.example.com", "*.example.org"]
    assert config["MOCK_API_ENABLED"] is False
    assert config["MAX_TIMEOUT_SECONDS"] == 12.5
    assert config["SECRET_KEY"] == "configured"
    assert mock_api_base_url(config) == "http://127.0.0.1:8080/mock/api"


@pytest.mark.parametrize(
    "environ",
    [
        {"APITF_PORT": "eighty"},
        {"APITF_PORT": "70000"},
        {"APITF_MOCK_API_ENABLED": "maybe"},
        {"APITF_MAX_REDIRECTS": "50"},
        {"APITF_MAX_RESPONSE_BYTES": "10"},
        {"APITF_AI_ENABLED": "sometimes"},
        {"APITF_AI_BASE_URL": "ftp://127.0.0.1:11434"},
        {"APITF_AI_BASE_URL": "http://user:pass@127.0.0.1:11434"},
        {"APITF_AI_TIMEOUT_SECONDS": "1"},
    ],
)
def test_invalid_values_fail_fast(environ):
    with pytest.raises(ConfigError):
        build_config(environ)
