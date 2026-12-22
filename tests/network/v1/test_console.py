"""Test API-key access to console identity."""

from typing import Any

from aioresponses import aioresponses
import pytest
from yarl import URL

from aiounifi.console import _SystemRequest
from aiounifi.controller import Controller
from aiounifi.errors import EndpointNotFound, ResponseError, Unauthorized


async def test_console_identity(
    mock_aioresponse: aioresponses, controller: Controller
) -> None:
    """Read the physical console identity without logging in or selecting a site."""
    payload = {"mac": "00:11:22:33:44:55", "name": "Console"}
    mock_aioresponse.get("https://host:8443/api/system", payload=payload)

    assert controller.console is controller.console
    assert await controller.console.get_info() == payload
    request = mock_aioresponse.requests[("get", URL("https://host:8443/api/system"))][0]
    assert request.kwargs["headers"]["X-API-KEY"] == "secret-key"
    assert request.kwargs["ssl"] == controller.connectivity.config.ssl_context
    assert len(mock_aioresponse.requests) == 1


@pytest.mark.parametrize(
    ("status", "error"), [(401, Unauthorized), (404, EndpointNotFound)]
)
async def test_console_error(
    mock_aioresponse: aioresponses,
    controller: Controller,
    status: int,
    error: type[Exception],
) -> None:
    """Expose authentication and missing-console errors to the caller."""
    mock_aioresponse.get("https://host:8443/api/system", status=status)
    with pytest.raises(error):
        await controller.console.get_info()


@pytest.mark.parametrize("payload", [{}, {"mac": None}, {"mac": ""}, {"data": []}])
async def test_console_invalid_identity(
    mock_aioresponse: aioresponses, controller: Controller, payload: dict[str, Any]
) -> None:
    """Do not return incomplete identity information."""
    mock_aioresponse.get("https://host:8443/api/system", payload=payload)
    with pytest.raises(ResponseError):
        await controller.console.get_info()


def test_system_request_path() -> None:
    """The request only supports the console identity endpoint."""
    with pytest.raises(ValueError, match="System request path"):
        _SystemRequest(path="/other")
