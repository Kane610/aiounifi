"""HTTP request mechanics shared by the console and Network APIs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from aiohttp import client_exceptions

from .errors import CertificateError, RequestError

if TYPE_CHECKING:
    from .models.configuration import Configuration


@dataclass(frozen=True)
class HttpResponse:
    """An HTTP response before API-specific status handling and decoding."""

    status: int
    headers: Mapping[str, str]
    body: bytes


async def request(
    config: Configuration,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    params: Mapping[str, str | int] | None = None,
    data: bytes | None = None,
) -> HttpResponse:
    """Send one request using the configured session and TLS settings."""
    try:
        async with config.session.request(
            method,
            url,
            params=params,
            data=data,
            headers=headers,
            ssl=config.ssl_context,
        ) as response:
            body = await response.read()
    except client_exceptions.ClientConnectorCertificateError as err:
        raise CertificateError(f"Error requesting data from {url}: {err}") from err
    except client_exceptions.ClientError as err:
        raise RequestError(f"Error requesting data from {url}: {err}") from None
    return HttpResponse(response.status, response.headers, body)
