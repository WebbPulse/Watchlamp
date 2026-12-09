"""The SSRF guard: blocked ranges, ports, schemes and DNS vetting."""

from __future__ import annotations

from ipaddress import IPv4Address, ip_address

import httpx
import pytest

from app.domains.checks.ssrf import (
    DnsResolutionError,
    SsrfBlockedError,
    is_allowed_port,
    is_blocked_address,
    system_resolver,
    vet_url,
)
from tests.domains.checks.fakes import FakeResolver

pytestmark = pytest.mark.anyio

BLOCKED = [
    "10.0.0.1",
    "172.16.5.4",
    "192.168.1.1",
    "127.0.0.1",
    "127.255.255.254",
    "169.254.10.10",
    "169.254.169.254",
    "100.64.0.1",
    "100.127.255.254",
    "0.0.0.0",  # noqa: S104
    "224.0.0.1",
    "239.255.255.250",
    "240.0.0.1",
    "255.255.255.255",
    "198.18.0.1",
    "192.0.0.8",
    "::",
    "::1",
    "fe80::1",
    "fc00::1",
    "fd12:3456::1",
    "fd00:ec2::254",
    "ff02::1",
    "ff0e::1",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:169.254.169.254",
    "::ffff:100.64.0.1",
    "::ffff:192.168.0.1",
    "64:ff9b::a9fe:a9fe",
    "2002:7f00:1::",
    "::127.0.0.1",
]

ALLOWED = ["93.184.216.34", "1.1.1.1", "8.8.8.8", "2606:4700:4700::1111", "::ffff:93.184.216.34"]


@pytest.mark.parametrize("address", BLOCKED)
def test_blocked_ranges_are_refused(address: str) -> None:
    """Every private, loopback, link-local, CGNAT, metadata, multicast and reserved form is blocked."""
    assert is_blocked_address(ip_address(address))


@pytest.mark.parametrize("address", ALLOWED)
def test_public_addresses_pass(address: str) -> None:
    """Public unicast addresses, including an IPv4-mapped public one, pass."""
    assert not is_blocked_address(ip_address(address))


@pytest.mark.parametrize(
    ("port", "allowed"),
    [
        (80, True),
        (443, True),
        (1024, True),
        (8080, True),
        (65535, True),
        (0, False),
        (22, False),
        (25, False),
        (1023, False),
    ],
)
def test_port_policy(port: int, allowed: bool) -> None:  # noqa: FBT001
    """Only 80, 443 and 1024-65535 are allowed."""
    assert is_allowed_port(port) is allowed


async def test_vet_pins_the_first_resolved_address() -> None:
    """A public hostname is pinned to its first address, keeping the hostname for SNI."""
    resolver = FakeResolver({"example.com": [["93.184.216.34", "93.184.216.35"]]})
    target = await vet_url(httpx.URL("https://Example.com/health"), resolver)
    assert target.hostname == "example.com"
    assert target.port == 443
    assert target.scheme == "https"
    assert target.address == IPv4Address("93.184.216.34")


async def test_vet_refuses_when_any_address_is_blocked() -> None:
    """One private answer among public ones blocks the whole target."""
    resolver = FakeResolver({"mixed.example": [["93.184.216.34", "10.1.2.3"]]})
    with pytest.raises(SsrfBlockedError, match=r"10\.1\.2\.3"):
        await vet_url(httpx.URL("http://mixed.example/"), resolver)


async def test_vet_refuses_v6_private_answers() -> None:
    """An AAAA answer in a blocked v6 range is refused."""
    resolver = FakeResolver({"v6.example": [["fd00:ec2::254"]]})
    with pytest.raises(SsrfBlockedError):
        await vet_url(httpx.URL("http://v6.example/"), resolver)


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://[::1]/", "http://[::ffff:169.254.169.254]/", "http://169.254.169.254/latest"],
)
async def test_vet_checks_address_literals_without_dns(url: str) -> None:
    """Address literals are vetted directly and never reach the resolver."""
    resolver = FakeResolver({})
    with pytest.raises(SsrfBlockedError):
        await vet_url(httpx.URL(url), resolver)
    assert resolver.calls == []


@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd", "gopher://example.com/"])
async def test_vet_refuses_other_schemes(url: str) -> None:
    """Only http and https are allowed."""
    with pytest.raises(SsrfBlockedError, match="scheme"):
        await vet_url(httpx.URL(url), FakeResolver({"example.com": [["93.184.216.34"]]}))


@pytest.mark.parametrize("url", ["http://example.com:22/", "https://example.com:1023/"])
async def test_vet_refuses_privileged_ports(url: str) -> None:
    """Ports below 1024 other than 80 and 443 are refused before any lookup."""
    resolver = FakeResolver({"example.com": [["93.184.216.34"]]})
    with pytest.raises(SsrfBlockedError, match="port"):
        await vet_url(httpx.URL(url), resolver)
    assert resolver.calls == []


async def test_vet_reports_unresolvable_hosts() -> None:
    """A lookup failure or an empty answer is a DNS error, not a block."""
    with pytest.raises(DnsResolutionError):
        await vet_url(httpx.URL("http://missing.example/"), FakeResolver({}))
    with pytest.raises(DnsResolutionError):
        await vet_url(httpx.URL("http://empty.example/"), FakeResolver({"empty.example": [[]]}))


async def test_system_resolver_parses_literals() -> None:
    """The default resolver returns addresses for a numeric host without querying DNS."""
    assert await system_resolver("127.0.0.1", 80) == [IPv4Address("127.0.0.1")]
