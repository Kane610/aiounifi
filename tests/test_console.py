"""Test the UniFi OS console interface independently of the Network API."""

from collections.abc import AsyncGenerator
from pathlib import Path
from ssl import SSLContext, create_default_context
from typing import Literal

from aiohttp import ClientConnectionError, ClientSession
from aioresponses import aioresponses
import orjson
import pytest
from yarl import URL

from aiounifi.controller import Controller
from aiounifi.errors import (
    AiounifiException,
    BadGateway,
    EndpointNotFound,
    Forbidden,
    NetworkApiError,
    RequestError,
    ResponseError,
    ServiceUnavailable,
    Unauthorized,
)
from aiounifi.models.configuration import Configuration

CONSOLE_URL = "https://host:8443/api/system"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
async def console_config() -> AsyncGenerator[Configuration]:
    """Configure an API key without a username, password, or login."""
    async with ClientSession() as session:
        yield Configuration(session, "host", api_key="secret-key")


@pytest.mark.parametrize(
    "fixture_name",
    [
        pytest.param("console_system.json", id="udm-pro"),
        pytest.param("console_system_udr.json", id="udr"),
        pytest.param("console_system_udm_se.json", id="udm-se"),
    ],
)
@pytest.mark.parametrize("tls_context", [False, create_default_context()])
async def test_console_identity(
    mock_aioresponse: aioresponses,
    console_config: Configuration,
    tls_context: SSLContext | Literal[False],
    fixture_name: str,
) -> None:
    """Read a sanitized real-console response with the configured TLS policy."""
    console_config.ssl_context = tls_context
    console_config.api_key = "  secret-key\n"
    payload = orjson.loads((FIXTURES / fixture_name).read_bytes())
    mock_aioresponse.get(CONSOLE_URL, payload=payload)
    controller = Controller(console_config)

    assert controller.console is controller.console
    assert await controller.console.get_info() == payload
    request = mock_aioresponse.requests[("get", URL(CONSOLE_URL))][0]
    assert request.kwargs["headers"] == {
        "Accept": "application/json",
        "X-API-KEY": "secret-key",
    }
    assert request.kwargs["ssl"] is tls_context
    assert request.kwargs["data"] is None
    assert len(mock_aioresponse.requests) == 1


async def test_console_identity_without_optional_fields(
    mock_aioresponse: aioresponses, console_config: Configuration
) -> None:
    """A console only needs to supply its MAC address."""
    payload = {"mac": "00:11:22:33:44:55"}
    mock_aioresponse.get(CONSOLE_URL, payload=payload)
    assert await Controller(console_config).console.get_info() == payload


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, Unauthorized),
        (403, Forbidden),
        (404, EndpointNotFound),
        (429, ResponseError),
        (500, ResponseError),
        (502, BadGateway),
        (503, ServiceUnavailable),
        (204, ResponseError),
    ],
)
async def test_console_error(
    mock_aioresponse: aioresponses,
    console_config: Configuration,
    status: int,
    error: type[AiounifiException],
) -> None:
    """Use console status handling, without Network errors or retries."""
    mock_aioresponse.get(CONSOLE_URL, status=status, repeat=True)
    with pytest.raises(error) as raised:
        await Controller(console_config).console.get_info()
    assert not isinstance(raised.value, NetworkApiError)
    assert len(mock_aioresponse.requests[("get", URL(CONSOLE_URL))]) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"<html></html>", id="html"),
        pytest.param(b"null", id="null"),
        pytest.param(b"[]", id="array"),
        pytest.param(b'"console"', id="string"),
        pytest.param(b"{}", id="no-mac"),
        pytest.param(b'{"mac":null}', id="null-mac"),
        pytest.param(b'{"mac":42}', id="numeric-mac"),
        pytest.param(b'{"mac":""}', id="empty-mac"),
        pytest.param(b'{"mac":"  "}', id="blank-mac"),
        pytest.param(b'{"data":[]}', id="empty-envelope"),
        pytest.param(b'{"data":[null]}', id="null-envelope-item"),
        pytest.param(b'{"data":[42]}', id="numeric-envelope-item"),
        pytest.param(b'{"data":[{"mac":"00:11:22:33:44:55"}]}', id="envelope"),
        pytest.param(b'{"mac":"00:11:22:33:44:55","name":null}', id="invalid-name"),
        pytest.param(
            b'{"mac":"00:11:22:33:44:55","directConnectDomain":[]}',
            id="invalid-domain",
        ),
    ],
)
async def test_console_invalid_identity(
    mock_aioresponse: aioresponses, console_config: Configuration, body: bytes
) -> None:
    """Malformed responses raise ResponseError instead of runtime type errors."""
    mock_aioresponse.get(CONSOLE_URL, body=body)
    with pytest.raises(ResponseError):
        await Controller(console_config).console.get_info()


@pytest.mark.parametrize("api_key", [None, "", "  "])
async def test_console_missing_key(
    mock_aioresponse: aioresponses,
    console_config: Configuration,
    api_key: str | None,
) -> None:
    """Require explicitly configured credentials before issuing a request."""
    console_config.api_key = api_key
    with pytest.raises(RequestError, match="api_key is required"):
        await Controller(console_config).console.get_info()
    assert not mock_aioresponse.requests


async def test_console_connection_failure(
    mock_aioresponse: aioresponses, console_config: Configuration
) -> None:
    """The shared HTTP layer translates connection failures for console calls."""
    mock_aioresponse.get(CONSOLE_URL, exception=ClientConnectionError("offline"))
    with pytest.raises(RequestError, match="offline"):
        await Controller(console_config).console.get_info()
