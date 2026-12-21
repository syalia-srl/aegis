"""Outbound HTTPS for a live Canvas mount, with an authorization check per hop."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import re
import ssl
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from . import exit as network
from .ops import OpError

MAX_REQUEST = 256 * 1024
MAX_RESPONSE = 2 * 1024 * 1024
MAX_REDIRECTS = 5
RESOURCE_TYPES = {
    "style": {"text/css"},
    "image": {
        "image/avif",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/x-icon",
    },
    "font": {
        "font/woff",
        "font/woff2",
        "font/ttf",
        "font/otf",
        "application/font-woff",
    },
}


class Request(BaseModel):
    model_config = {"extra": "forbid"}

    url: str = Field(max_length=8192)
    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    kind: Literal["fetch", "image", "style", "font"] = "fetch"
    body_base64: str | None = Field(
        default=None, max_length=4 * ((MAX_REQUEST + 2) // 3)
    )
    content_type: str | None = Field(default=None, max_length=256, pattern=r"^[ -~]+$")


def destination(value: str) -> httpx.URL:
    try:
        # Keep authority parsing identical for grants, DNS, HTTP Host and TLS.
        url = httpx.URL(value)
        if (
            url.scheme == "https"
            and url.host.rstrip(".")
            and not url.userinfo
            and "@"
            not in value.partition("://")[2].split("/")[0].split("?")[0].split("#")[0]
            and not re.search(r"[\\\x00-\x20\x7f]", value)
            and "%" not in url.host
            and (url.port is None or 0 < url.port < 65536)
        ):
            return url.copy_with(host=url.host.rstrip("."), fragment=None)
    except (httpx.InvalidURL, ValueError):
        pass
    raise OpError(
        "bad_destination", "An absolute HTTPS URL without credentials is required"
    )


def origin(url: httpx.URL) -> str:
    return f"https://{url.netloc.decode('ascii')}"


def grant_origin(value: str) -> str:
    url = destination(value)
    if url.raw_path != b"/" or "#" in value:
        raise OpError(
            "bad_destination", "Specify an HTTPS origin without a path or query"
        )
    return origin(url)


async def public_addresses(host: str, port: int) -> list[str]:
    resolved = await network.resolve(host, port)
    # The exit policy rejects nonpublic addresses. Also exclude transition
    # prefixes that can encode a different IPv4 destination at the gateway.
    for address in resolved:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and (
            ip not in ipaddress.IPv6Network("2000::/3") or ip.sixtofour is not None
        ):
            raise ValueError("IPv6 transition address")
    return resolved


class HTTPS:
    def __init__(
        self,
        *,
        resolve: Callable[[str, int], Awaitable[list[str]]] = public_addresses,
        verify: ssl.SSLContext | None = None,
    ):
        self.resolve = resolve
        self.verify = verify
        self.excluded_hosts: set[str] = set()

    def check_host(self, url: httpx.URL) -> None:
        if url.raw_host.decode("ascii") in self.excluded_hosts:
            raise OpError("bad_destination", "Aegis hosts cannot be HTTPS destinations")

    async def fetch(self, request: Request, authorize: Callable[[str], None]) -> dict:
        url = destination(request.url)
        method = request.method
        if request.kind != "fetch" and method != "GET":
            raise OpError("bad_params", "Resource requests must use GET")
        try:
            body = base64.b64decode(request.body_base64 or "", validate=True)
        except ValueError as exc:
            raise OpError("bad_params", "Invalid base64 request body") from exc
        if len(body) > MAX_REQUEST or (body and method in ("GET", "HEAD")):
            raise OpError("bad_params", "Invalid request body for this method")
        headers = {"Accept-Encoding": "identity"}
        if request.content_type is not None:
            headers["Content-Type"] = request.content_type

        try:
            async with asyncio.timeout(10):
                for hop in range(MAX_REDIRECTS + 1):
                    self.check_host(url)
                    key = origin(url)
                    authorize(key)
                    host = url.raw_host.decode("ascii")
                    try:
                        addresses = await self.resolve(host, url.port or 443)
                    except (OSError, ValueError) as exc:
                        raise OpError(
                            "bad_destination", "Destination resolution refused"
                        ) from exc
                    if self.verify is None:
                        self.verify = await asyncio.to_thread(
                            httpx.create_ssl_context, trust_env=False
                        )
                    authorize(key)
                    pinned = url.copy_with(host=str(ipaddress.ip_address(addresses[0])))
                    # Each hop owns its connection and cookie jar. DNS cannot
                    # change the dialed address, while TLS verifies the origin.
                    async with httpx.AsyncClient(
                        verify=self.verify, trust_env=False
                    ) as client:
                        async with client.stream(
                            method,
                            pinned,
                            content=body,
                            headers={**headers, "Host": url.netloc.decode("ascii")},
                            extensions={"sni_hostname": host},
                        ) as response:
                            authorize(key)
                            location = response.headers.get("location")
                            status = response.status_code
                            if location is not None and status in (
                                301,
                                302,
                                303,
                                307,
                                308,
                            ):
                                if hop == MAX_REDIRECTS:
                                    raise OpError(
                                        "too_many_redirects",
                                        "HTTPS redirect limit reached",
                                    )
                                if (status == 303 and method != "HEAD") or (
                                    status in (301, 302) and method == "POST"
                                ):
                                    method, body = "GET", b""
                                    headers.pop("Content-Type", None)
                                url = destination(str(url.join(location)))
                                continue
                            content_type = response.headers.get("content-type", "")[
                                :256
                            ]
                            mime = content_type.partition(";")[0].strip().lower()
                            allowed = RESOURCE_TYPES.get(request.kind)
                            if allowed is not None and mime not in allowed:
                                raise OpError(
                                    "bad_resource", "Unexpected HTTPS resource type"
                                )
                            if (
                                response.headers.get(
                                    "content-encoding", "identity"
                                ).lower()
                                != "identity"
                            ):
                                raise OpError(
                                    "bad_resource",
                                    "Compressed HTTPS responses are unsupported",
                                )
                            data = bytearray()
                            async for chunk in response.aiter_raw(chunk_size=65536):
                                authorize(key)
                                if len(data) + len(chunk) > MAX_RESPONSE:
                                    raise OpError(
                                        "response_too_large",
                                        "HTTPS response exceeds the byte limit",
                                    )
                                data.extend(chunk)
                            authorize(key)
                            return {
                                "url": str(url),
                                "status": status,
                                "content_type": content_type,
                                "body_base64": base64.b64encode(data).decode("ascii"),
                            }
        except (httpx.HTTPError, TimeoutError) as exc:
            raise OpError("network_error", "HTTPS request failed") from exc
        raise AssertionError("HTTPS redirect loop ended without a response")
