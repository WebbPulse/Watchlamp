"""The SSRF guard: vet a URL's scheme, port and every resolved address before connecting."""

from __future__ import annotations

import asyncio
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    import httpx

type IPAddress = IPv4Address | IPv6Address
type Resolver = Callable[[str, int], Awaitable[Sequence[IPAddress]]]
type Scheme = Literal["http", "https"]

DEFAULT_PORTS: dict[Scheme, int] = {"http": 80, "https": 443}
PRIVILEGED_PORT_CEILING = 1023
MAX_PORT = 65535

BLOCKED_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = tuple(
    ip_network(network)
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "169.254.169.254/32",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fd00:ec2::254/128",
        "fe80::/10",
        "ff00::/8",
    )
)
NAT64_NETWORK = IPv6Network("64:ff9b::/96")


class SsrfBlockedError(Exception):
    """The target is not allowed: a blocked scheme, port or address."""


class DnsResolutionError(Exception):
    """The target's hostname did not resolve to any address."""


@dataclass(frozen=True, slots=True)
class VettedTarget:
    """A target whose every resolved address passed the guard, pinned to one of them.

    Attributes:
        scheme: The URL scheme.
        hostname: The ASCII hostname, used for SNI and the Host header.
        port: The destination port.
        address: The vetted address the connection must go to.
    """

    scheme: Scheme
    hostname: str
    port: int
    address: IPAddress


def _embedded_ipv4(address: IPv6Address) -> list[IPv4Address]:
    """List the IPv4 addresses an IPv6 address carries through a transition mechanism.

    Args:
        address: The IPv6 address to unpack.

    Returns:
        Each embedded IPv4 address: IPv4-mapped, NAT64, 6to4 and Teredo forms.
    """
    embedded: list[IPv4Address] = []
    if address.ipv4_mapped is not None:
        embedded.append(address.ipv4_mapped)
    if address in NAT64_NETWORK:
        embedded.append(IPv4Address(int(address) & 0xFFFFFFFF))
    if address.sixtofour is not None:
        embedded.append(address.sixtofour)
    if address.teredo is not None:
        embedded.extend(address.teredo)
    return embedded


def is_blocked_address(address: IPAddress) -> bool:
    """Report whether an address is outside the public unicast internet.

    Blocks private, loopback, link-local, CGNAT, cloud metadata, multicast,
    reserved and unspecified addresses, and IPv6 forms that embed any of them.

    Args:
        address: The address to check.

    Returns:
        True when a check must not connect to the address.
    """
    if isinstance(address, IPv6Address) and any(is_blocked_address(inner) for inner in _embedded_ipv4(address)):
        return True
    if any(address in network for network in BLOCKED_NETWORKS):
        return True
    return (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def is_allowed_port(port: int) -> bool:
    """Report whether a destination port is allowed: 80, 443 or 1024-65535.

    Args:
        port: The destination port.

    Returns:
        True when the port may be probed.
    """
    return port in DEFAULT_PORTS.values() or PRIVILEGED_PORT_CEILING < port <= MAX_PORT


async def system_resolver(host: str, port: int) -> list[IPAddress]:
    """Resolve a hostname through the operating system, without connecting.

    Args:
        host: The hostname or address literal.
        port: The destination port, passed through to `getaddrinfo`.

    Returns:
        The distinct resolved addresses, in resolver order.
    """
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[IPAddress] = []
    for _family, _kind, _proto, _canonname, sockaddr in infos:
        raw = sockaddr[0]
        if isinstance(raw, str):
            address = ip_address(raw.split("%", 1)[0])
            if address not in addresses:
                addresses.append(address)
    return addresses


def _scheme(url: httpx.URL) -> Scheme:
    """Narrow a URL's scheme to the allowed ones.

    Args:
        url: The URL to check.

    Returns:
        `http` or `https`.

    Raises:
        SsrfBlockedError: For any other scheme.
    """
    if url.scheme == "http":
        return "http"
    if url.scheme == "https":
        return "https"
    msg = f"scheme {url.scheme!r} is not allowed"
    raise SsrfBlockedError(msg)


async def vet_url(url: httpx.URL, resolver: Resolver) -> VettedTarget:
    """Check a URL against the guard and pin it to a vetted address.

    The hostname is resolved once. If any resolved address is blocked the
    whole target is refused, and the returned target carries the first
    address so the connection cannot be rebound by a later lookup.

    Args:
        url: The absolute URL about to be requested.
        resolver: Resolves a hostname and port to addresses.

    Returns:
        The vetted, pinned target.

    Raises:
        SsrfBlockedError: When the scheme, port or any resolved address is blocked.
        DnsResolutionError: When the hostname does not resolve.
    """
    scheme = _scheme(url)
    hostname = url.raw_host.decode("ascii").lower()
    if not hostname:
        msg = "the URL has no host"
        raise SsrfBlockedError(msg)
    port = url.port if url.port is not None else DEFAULT_PORTS[scheme]
    if not is_allowed_port(port):
        msg = f"port {port} is not allowed"
        raise SsrfBlockedError(msg)
    try:
        addresses: Sequence[IPAddress] = [ip_address(hostname)]
    except ValueError:
        try:
            addresses = await resolver(hostname, port)
        except OSError as exc:
            msg = f"{hostname} did not resolve: {exc}"
            raise DnsResolutionError(msg) from exc
    if not addresses:
        msg = f"{hostname} resolved to no addresses"
        raise DnsResolutionError(msg)
    blocked = [address for address in addresses if is_blocked_address(address)]
    if blocked:
        msg = f"{hostname} resolves to blocked address {blocked[0]}"
        raise SsrfBlockedError(msg)
    return VettedTarget(scheme=scheme, hostname=hostname, port=port, address=addresses[0])
