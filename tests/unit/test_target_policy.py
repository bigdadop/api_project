"""Outbound request policy: allowlist, SSRF blocking, mock API exception, DNS rebinding."""

import ipaddress
import socket

import pytest

from app.services.target_policy import AllowRule, MockTarget, TargetPolicy, TargetPolicyError, non_public_reason

PUBLIC_IP = "93.184.216.34"


def fake_resolver(mapping):
    """Resolver returning fixed addresses; fails loudly for unexpected lookups."""

    def resolve(host, port):
        if host not in mapping:
            raise socket.gaierror(f"unexpected lookup of {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in mapping[host]]

    return resolve


@pytest.fixture
def policy():
    return TargetPolicy(
        allowed_hosts=["api.example.com", "*.staging.example.com", "api.example.com:8443", "internal.example.com"],
        mock_target=MockTarget("127.0.0.1", 5050),
        resolver=fake_resolver(
            {
                "api.example.com": [PUBLIC_IP],
                "a.staging.example.com": [PUBLIC_IP],
                "internal.example.com": ["10.0.0.5"],
            }
        ),
    )


def blocked(policy, url):
    with pytest.raises(TargetPolicyError) as info:
        policy.check_url(url)
    return info.value


# -- allowlist -----------------------------------------------------------------


def test_allowlisted_public_host_is_allowed(policy):
    checked = policy.check_url("https://api.example.com/products?x=1")
    assert (checked.host, checked.port, checked.addresses) == ("api.example.com", 443, (PUBLIC_IP,))
    assert not checked.via_mock_exception


def test_host_not_on_allowlist_is_blocked_without_dns_lookup(policy):
    error = blocked(policy, "https://evil.example.org/")
    assert error.code == "HOST_NOT_ALLOWED"
    assert "APITF_ALLOWED_TARGET_HOSTS" in str(error)


def test_wildcard_matches_subdomains_only(policy):
    assert policy.check_url("https://a.staging.example.com/").host == "a.staging.example.com"
    assert blocked(policy, "https://staging.example.com/").code == "HOST_NOT_ALLOWED"


def test_entry_without_port_allows_only_standard_ports(policy):
    assert policy.check_url("http://api.example.com/").port == 80
    assert policy.check_url("https://api.example.com:8443/").port == 8443  # explicitly listed
    error = blocked(policy, "https://api.example.com:9000/")
    assert error.code == "HOST_NOT_ALLOWED" and "Port 9000" in str(error)


def test_empty_allowlist_blocks_everything_external():
    error = blocked(TargetPolicy(), "https://api.example.com/")
    assert error.code == "HOST_NOT_ALLOWED"


@pytest.mark.parametrize("entry", ["", "bad host", "host:99999", "[::1", "*.:80"])
def test_invalid_allowlist_entries_are_rejected(entry):
    with pytest.raises(ValueError):
        AllowRule.parse(entry)


# -- non-public destinations ---------------------------------------------------


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://127.0.0.1/", "loopback"),
        ("http://127.0.0.1:22/", "loopback"),
        ("http://[::1]/", "loopback"),
        ("http://10.1.2.3/", "private"),
        ("http://172.16.0.1/", "private"),
        ("http://192.168.1.1/admin", "private"),
        ("http://169.254.169.254/latest/meta-data/", "metadata"),
        ("http://[fd00:ec2::254]/", "metadata"),
        ("http://100.100.100.200/", "metadata"),
        ("http://169.254.10.10/", "link-local"),
        ("http://[fe80::1]/", "link-local"),
        ("http://0.0.0.0/", "unspecified"),
        ("http://100.64.0.1/", "non-public"),
        ("http://224.0.0.1/", "multicast"),
        ("http://[::ffff:127.0.0.1]/", "loopback"),
    ],
)
def test_non_public_ip_literals_are_always_blocked(policy, url, reason):
    error = blocked(policy, url)
    assert error.code == "BLOCKED_DESTINATION"
    assert reason in str(error)


def test_allowlisted_host_resolving_to_private_ip_is_blocked(policy):
    error = blocked(policy, "https://internal.example.com/")
    assert error.code == "BLOCKED_DESTINATION"
    assert "10.0.0.5" in str(error) and "private" in str(error)


def test_allowlist_cannot_reenable_private_addresses():
    policy = TargetPolicy(allowed_hosts=["10.0.0.5", "127.0.0.1"])
    assert blocked(policy, "http://10.0.0.5/").code == "BLOCKED_DESTINATION"
    assert blocked(policy, "http://127.0.0.1/").code == "BLOCKED_DESTINATION"


def test_metadata_hostname_is_blocked_even_if_allowlisted():
    policy = TargetPolicy(allowed_hosts=["metadata.google.internal"])
    error = blocked(policy, "http://metadata.google.internal/computeMetadata/v1/")
    assert "metadata" in str(error)


@pytest.mark.parametrize(
    "address",
    ["2002:7f00:1::", "64:ff9b::a00:1", "::ffff:10.0.0.1"],  # 6to4 / NAT64 / mapped wrappers around private IPv4
)
def test_ipv4_tunnelled_in_ipv6_is_classified(address):
    assert non_public_reason(ipaddress.ip_address(address)) is not None


def test_public_address_has_no_reason():
    assert non_public_reason(ipaddress.ip_address(PUBLIC_IP)) is None


# -- URL shape -----------------------------------------------------------------


def test_url_credentials_are_rejected(policy):
    error = blocked(policy, "https://user:pass@api.example.com/")
    assert error.code == "URL_CREDENTIALS"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://api.example.com/", "gopher://api.example.com/", "//x"])
def test_non_http_schemes_are_rejected(policy, url):
    assert blocked(policy, url).code == "INVALID_URL"


@pytest.mark.parametrize(
    "url", ["https://api.example.com/a b", "https://api.example.com\\@evil.com/", "https://api.example.com/\n"]
)
def test_whitespace_and_backslashes_are_rejected(policy, url):
    assert blocked(policy, url).code == "INVALID_URL"


def test_unresolvable_host_reports_dns_failure():
    policy = TargetPolicy(allowed_hosts=["missing.example.com"], resolver=fake_resolver({}))
    assert blocked(policy, "https://missing.example.com/").code == "DNS_RESOLUTION_FAILED"


# -- the narrow mock API exception ------------------------------------------------


def test_mock_api_path_on_exact_origin_is_allowed(policy):
    checked = policy.check_url("http://127.0.0.1:5050/mock/api/products/1")
    assert checked.via_mock_exception


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:5050/api/v1/environments",  # the framework's own API
        "http://127.0.0.1:5050/mock/apix",  # prefix trick
        "http://127.0.0.1:5050/mock/api/%2e%2e/%2e%2e/api/v1/runs",  # encoded traversal
        "http://127.0.0.1:5051/mock/api/health",  # other local port
        "https://127.0.0.1:5050/mock/api/health",  # other scheme
        "http://localhost:5050/mock/api/health",  # alias of the mock host
    ],
)
def test_mock_exception_is_narrow(policy, url):
    assert blocked(policy, url).code == "BLOCKED_DESTINATION"


def test_dot_segment_traversal_cannot_escape_the_mock_prefix(policy):
    from app.services.http_executor import HttpRequestSpec

    # Requests are checked after normalization, exactly as they will be sent.
    prepared = HttpRequestSpec("GET", "http://127.0.0.1:5050/mock/api/../../api/v1/environments").full_url()
    assert blocked(policy, prepared).code == "BLOCKED_DESTINATION"


def test_mock_exception_disabled():
    policy = TargetPolicy(mock_target=None)
    assert blocked(policy, "http://127.0.0.1:5050/mock/api/health").code == "BLOCKED_DESTINATION"


# -- connect-time peer check (DNS rebinding defence) ---------------------------


def test_peer_check_rejects_private_peer_for_public_host(policy):
    with pytest.raises(TargetPolicyError, match="DNS rebinding"):
        policy.check_peer("api.example.com", 443, "127.0.0.1")


def test_peer_check_allows_public_peer(policy):
    policy.check_peer("api.example.com", 443, PUBLIC_IP)


def test_peer_check_allows_mock_api_only_on_its_origin(policy):
    policy.check_peer("127.0.0.1", 5050, "127.0.0.1")
    with pytest.raises(TargetPolicyError):
        policy.check_peer("127.0.0.1", 6000, "127.0.0.1")


def test_describe_lists_rules(policy):
    description = policy.describe()
    assert "*.staging.example.com" in description["allowed_hosts"]
    assert description["mock_api_exception"] == "http://127.0.0.1:5050/mock/api/"


# -- opt-in local ports ----------------------------------------------------------------


@pytest.fixture
def local_policy():
    return TargetPolicy(
        mock_target=MockTarget("127.0.0.1", 5050),
        resolver=fake_resolver({}),
        local_ports=[3000, 8000, 5050],  # 5050 is the framework's own port: ignored
        own_port=5050,
    )


@pytest.mark.parametrize("url", ["http://localhost:3000/api", "http://127.0.0.1:8000/", "https://[::1]:3000/x"])
def test_allowed_local_ports_are_reachable(local_policy, url):
    checked = local_policy.check_url(url)
    assert checked.via_local_exception and not checked.via_mock_exception


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:3001/",  # port not allowed
        "http://localhost/",  # port 80 not allowed
        "http://127.0.0.2:3000/",  # only the exact loopback names are exceptions
        "http://0.0.0.0:3000/",
        "http://api.localhost:3000/",
        "http://192.168.1.10:3000/",  # the local network stays blocked
    ],
)
def test_other_local_destinations_stay_blocked(local_policy, url):
    error = blocked(local_policy, url)
    assert error.code == "BLOCKED_DESTINATION"


def test_blocked_local_port_explains_how_to_opt_in(local_policy):
    assert "Local APIs" in str(blocked(local_policy, "http://localhost:3001/"))


def test_the_frameworks_own_port_can_never_be_opened(local_policy):
    assert 5050 not in local_policy.local_ports
    # 127.0.0.1:5050 is the mock API's origin: only /mock/api/ paths are reachable there
    assert "Only the bundled mock API" in str(blocked(local_policy, "http://127.0.0.1:5050/api/v1/environments"))
    # other spellings of this computer on the framework's port are refused outright
    for url in ("http://localhost:5050/api/v1/environments", "http://[::1]:5050/", "https://127.0.0.1:5050/"):
        assert "own port" in str(blocked(local_policy, url)), url
    # the mock API exception still works
    assert local_policy.check_url("http://127.0.0.1:5050/mock/api/health").via_mock_exception


def test_redirects_into_a_local_service_can_be_refused(local_policy):
    error = blocked_with(local_policy, "http://localhost:3000/", allow_local=False)
    assert "redirect" in str(error) and error.code == "BLOCKED_DESTINATION"


def test_peer_check_accepts_loopback_only_for_allowed_local_ports(local_policy):
    local_policy.check_peer("localhost", 3000, "127.0.0.1")
    local_policy.check_peer("localhost", 3000, "::1")
    with pytest.raises(TargetPolicyError):
        local_policy.check_peer("localhost", 3001, "127.0.0.1")
    with pytest.raises(TargetPolicyError):
        local_policy.check_peer("localhost", 3000, "10.0.0.5")  # not loopback


def test_local_ports_are_off_by_default(policy):
    assert policy.local_ports == frozenset()
    assert blocked(policy, "http://localhost:3000/").code == "BLOCKED_DESTINATION"
    assert policy.describe()["local_ports"] == []


# -- blocked sites carry their host, so the dashboard can offer to allow them -----------


def test_host_not_allowed_carries_host_and_port(policy):
    error = blocked(policy, "https://www.google.com/search?q=x")
    assert (error.code, error.host, error.port) == ("HOST_NOT_ALLOWED", "www.google.com", 443)
    assert "Allow it once in the dashboard" in str(error)


def test_other_blocks_do_not_offer_permission(policy):
    error = blocked(policy, "http://10.0.0.1/")
    assert error.host is None


def blocked_with(policy, url, **kwargs):
    with pytest.raises(TargetPolicyError) as info:
        policy.check_url(url, **kwargs)
    return info.value
