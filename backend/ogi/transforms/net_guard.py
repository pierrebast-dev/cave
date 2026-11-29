"""Outbound request guard for transforms that fetch user- or agent-supplied URLs.

Web transforms fetch URLs that come from the graph, from scraped pages or from the
AI Investigator. Without a guard, a crafted value (or a redirect) could make the
backend call services on the local machine or the private network, for example
the Cave API itself or a cloud metadata endpoint (SSRF).

``guarded_client`` returns an ``httpx.AsyncClient`` whose request hook resolves the
target host and refuses loopback, private, link-local, reserved and multicast
addresses. httpx runs request hooks for every redirect hop, so redirects to an
internal address are refused too.

Known limit: the address is checked at resolve time, then httpx resolves again
when it connects. A DNS server that changes its answer between the two lookups
can still slip through. This is an accepted residual risk for a local tool.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Any

import httpx

_BLOCKED_NAMES = {"localhost", "localhost.localdomain"}


class BlockedHostError(httpx.RequestError):
    """Raised when a transform tries to reach a non-public address."""


def is_blocked_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # Only globally routable unicast addresses are allowed. ``is_global`` also
    # rejects CGNAT (100.64.0.0/10) and other special-purpose ranges.
    return not ip.is_global or ip.is_multicast


async def is_blocked_host(hostname: str | None) -> bool:
    """True when ``hostname`` is empty, local, or resolves to any non-public address."""
    host = (hostname or "").strip().lower().strip("[]").rstrip(".")
    if not host or host in _BLOCKED_NAMES or host.endswith((".localhost", ".local")):
        return True
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    else:
        return is_blocked_ip(host)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Unresolvable: let httpx raise its normal connection error.
        return False
    except (UnicodeError, ValueError):
        # Malformed hostname: refuse rather than let an odd error escape.
        return True
    return any(is_blocked_ip(str(info[4][0])) for info in infos)


async def _guard_request(request: httpx.Request) -> None:
    if request.url.scheme not in ("http", "https"):
        raise BlockedHostError(f"Blocked URL scheme: {request.url.scheme}", request=request)
    if await is_blocked_host(request.url.host):
        raise BlockedHostError(
            f"Blocked request to a local or private address: {request.url.host}",
            request=request,
        )


def guarded_client(**kwargs: Any) -> httpx.AsyncClient:
    """``httpx.AsyncClient`` that refuses local and private targets on every hop."""
    hooks = dict(kwargs.pop("event_hooks", None) or {})
    hooks["request"] = [_guard_request, *hooks.get("request", [])]
    return httpx.AsyncClient(event_hooks=hooks, **kwargs)
