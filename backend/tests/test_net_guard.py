"""Tests for the outbound SSRF guard used by web transforms."""

import socket

import httpx
import pytest

from ogi.transforms import net_guard
from ogi.transforms.net_guard import BlockedHostError, guarded_client, is_blocked_host, is_blocked_ip


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "100.64.0.1",
        "not-an-ip",
    ],
)
def test_is_blocked_ip_blocks_non_public_addresses(ip: str):
    assert is_blocked_ip(ip) is True


@pytest.mark.parametrize("ip", ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111"])
def test_is_blocked_ip_allows_public_addresses(ip: str):
    assert is_blocked_ip(ip) is False


@pytest.mark.parametrize(
    "host", ["", None, "localhost", "LOCALHOST.", "printer.local", "app.localhost", "[::1]", "127.0.0.1"]
)
async def test_is_blocked_host_literal_and_local_names(host):
    assert await is_blocked_host(host) is True


async def test_is_blocked_host_resolves_names(monkeypatch: pytest.MonkeyPatch):
    answers = {
        "rebind.example": "127.0.0.1",
        "public.example": "93.184.216.34",
    }

    async def fake_getaddrinfo(self, host, port, **kwargs):
        if host not in answers:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers[host], 0))]

    monkeypatch.setattr(type(net_guard.asyncio.get_running_loop()), "getaddrinfo", fake_getaddrinfo)
    assert await is_blocked_host("rebind.example") is True
    assert await is_blocked_host("public.example") is False
    # Unresolvable names are left to httpx, which fails with a normal connect error.
    assert await is_blocked_host("nxdomain.example") is False


async def test_guarded_client_refuses_redirect_to_internal_address():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "93.184.216.34":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="secret")

    async with guarded_client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        with pytest.raises(BlockedHostError):
            await client.get("http://93.184.216.34/")


async def test_guarded_client_refuses_direct_internal_address():
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    async with guarded_client(transport=transport) as client:
        with pytest.raises(BlockedHostError):
            await client.get("http://127.0.0.1:8000/api/v1/projects")
