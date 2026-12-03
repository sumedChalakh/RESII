"""
Anti-regression tests for SSRF protection constants (Amendment 1).
Ensures the blocklist in api/constants.py can only grow and never shrinks or relaxes.
"""

import ipaddress
from api.constants import (
    ALLOWED_PORTS,
    ALLOWED_SCHEMES,
    MAX_REDIRECTS,
    BLOCKED_IP_NETWORKS,
    SSRF_BLOCKED_HOSTNAMES,
    SSRF_BLOCKED_HOSTNAME_SUFFIXES,
)
from api.jobs_engine.connectors.base import is_safe_external_url


def test_ssrf_blocklist_cidrs_cannot_shrink():
    """Verify every required IPv4 and IPv6 CIDR remains in BLOCKED_IP_NETWORKS."""
    expected_cidrs = {
        # IPv4
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "255.255.255.255/32",
        # IPv6
        "::/128",
        "::1/128",
        "::ffff:0:0/96",
        "64:ff9b::/96",
        "100::/64",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    }
    actual_cidrs = {str(net) for net in BLOCKED_IP_NETWORKS}
    missing = expected_cidrs - actual_cidrs
    assert not missing, f"SSRF blocklist regression! Removed CIDRs: {sorted(missing)}"


def test_ssrf_blocked_hostnames_and_suffixes_intact():
    """Verify required blocked hostnames and suffixes remain present."""
    expected_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}
    assert expected_hosts.issubset(SSRF_BLOCKED_HOSTNAMES)

    expected_suffixes = {".local", ".internal", ".arpa", ".localhost"}
    assert expected_suffixes.issubset(set(SSRF_BLOCKED_HOSTNAME_SUFFIXES))


def test_ssrf_ports_schemes_and_redirect_cap():
    """Verify ports, schemes, and redirect limit remain strict."""
    assert ALLOWED_PORTS == {80, 443}
    assert ALLOWED_SCHEMES == {"http", "https"}
    assert MAX_REDIRECTS <= 5 and MAX_REDIRECTS >= 1


def test_ssrf_guard_rejects_all_required_vectors():
    """Verify runtime enforcement rejects metadata, loopback, RFC1918, non-standard ports, and schemes."""
    blocked_urls = [
        "http://0.0.0.0/",
        "http://127.0.0.1/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://[::1]/",
        "http://internal.local/",
        "http://service.internal/",
        "https://example.com:8443/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
    ]
    for url in blocked_urls:
        safe, reason = is_safe_external_url(url)
        assert safe is False, f"Expected SSRF guard to block {url}, but got safe=True"
