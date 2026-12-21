"""Client IP and scheme behind optional trusted reverse proxies."""

import ipaddress
from functools import lru_cache

from starlette.types import Scope

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@lru_cache(maxsize=16)
def trusted_networks(spec: str) -> tuple[Network, ...]:
    """Parse TRUSTED_PROXIES ("10.0.0.1, 172.16.0.0/12") into networks."""
    return tuple(
        ipaddress.ip_network(part.strip(), strict=False) for part in spec.split(",") if part.strip()
    )


def _is_trusted(address: str, networks: tuple[Network, ...]) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in network for network in networks)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def client_ip(scope: Scope, trusted_proxies: str) -> str:
    """The peer address; X-Forwarded-For only counts when the peer is a trusted proxy.

    The chain is read right to left, skipping trusted proxies, so a client cannot spoof its
    address by sending its own X-Forwarded-For header.
    """
    peer = (scope.get("client") or ("unknown", 0))[0]
    networks = trusted_networks(trusted_proxies)
    if not networks or not _is_trusted(peer, networks):
        return peer
    forwarded = _header(scope, b"x-forwarded-for")
    if not forwarded:
        return peer
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not _is_trusted(hop, networks):
            return hop
    return hops[0] if hops else peer


def is_https(scope: Scope, trusted_proxies: str) -> bool:
    if scope.get("scheme") == "https":
        return True
    peer = (scope.get("client") or ("", 0))[0]
    networks = trusted_networks(trusted_proxies)
    if networks and _is_trusted(peer, networks):
        return (_header(scope, b"x-forwarded-proto") or "").split(",")[0].strip() == "https"
    return False
