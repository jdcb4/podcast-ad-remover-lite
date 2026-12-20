"""Bounded redirects; restricted mode connects only to the validated address.

HTTPX's documented sni_hostname extension preserves TLS hostname verification
when connecting to a pinned IP: https://www.python-httpx.org/advanced/extensions/
"""

import asyncio
import ipaddress
import logging
import socket
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from urllib.parse import urljoin

import httpx

from app.core.network_policy import private_allowed
from app.core.url_utils import validate_http_url

MAX_REDIRECTS = 8


def max_download_redirects() -> int:
    """Snapshot the shared RSS/audio/artwork limit once per download."""
    from app.infra.settings_store import load_settings

    value = load_settings().get("download_max_redirects")
    if type(value) is not int:
        logging.getLogger(__name__).warning(
            "Invalid saved redirect limit. Using the legacy limit of %d.", MAX_REDIRECTS
        )
        return MAX_REDIRECTS
    return max(0, min(50, value))


def request_target(url: str) -> tuple[str | httpx.URL, dict[str, str], dict[str, str]]:
    validate_http_url(url, allow_private=True)
    parsed = httpx.URL(url)
    if private_allowed():
        return url, {}, {}
    if parsed.username or parsed.password:
        raise ValueError("URL credentials are not supported in restricted network mode")
    addresses = socket.getaddrinfo(
        parsed.host,
        parsed.port or (443 if parsed.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    ips = list(dict.fromkeys(address[4][0] for address in addresses))
    if not ips or any(
        not address.is_global or address.is_multicast for address in map(ipaddress.ip_address, ips)
    ):
        raise ValueError("Private or non-public network target is not allowed")
    return (
        parsed.copy_with(host=ips[0]),
        {"Host": parsed.netloc.decode("ascii")},
        {"sni_hostname": parsed.host},
    )


@contextmanager
def stream_get(
    client: httpx.Client, url: str, *, timeout: float = 30.0
) -> Generator[httpx.Response]:
    redirect_limit = max_download_redirects()
    visited: set[str] = set()
    for hop in range(redirect_limit + 1):
        if url in visited:
            raise ValueError("Redirect loop detected")
        visited.add(url)
        target, headers, extensions = request_target(url)
        with client.stream(
            "GET",
            target,
            headers=headers,
            extensions=extensions,
            follow_redirects=False,
            timeout=timeout,
        ) as response:
            if not response.is_redirect:
                # Relative feed links resolve against the final origin, not the pinned IP.
                response.extensions["logical_url"] = url
                yield response
                return
            location = response.headers.get("location")
            if not location or hop == redirect_limit:
                raise ValueError("Invalid redirect or too many redirects")
            url = urljoin(url, location)


@asynccontextmanager
async def async_stream_get(
    client: httpx.AsyncClient, url: str, *, request_timeout: float = 300.0
) -> AsyncGenerator[httpx.Response]:
    redirect_limit = await asyncio.to_thread(max_download_redirects)
    visited: set[str] = set()
    for hop in range(redirect_limit + 1):
        if url in visited:
            raise ValueError("Redirect loop detected")
        visited.add(url)
        target, headers, extensions = await asyncio.to_thread(request_target, url)
        # Identify the podcast client on every validated media redirect, including CDNs.
        headers["User-Agent"] = "PodcastAdRemoverLite/0.1 (personal RSS podcast client)"
        async with client.stream(
            "GET",
            target,
            headers=headers,
            extensions=extensions,
            follow_redirects=False,
            timeout=request_timeout,
        ) as response:
            if not response.is_redirect:
                yield response
                return
            location = response.headers.get("location")
            if not location or hop == redirect_limit:
                raise ValueError("Invalid redirect or too many redirects")
            url = urljoin(url, location)
