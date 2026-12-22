"""Read UniFi OS console information with an API key."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

from .errors import ResponseError
from .network.v1.connectivity import Connectivity
from .network.v1.models.api import ApiRequest

if TYPE_CHECKING:
    from .models.configuration import Configuration


class ConsoleInfo(TypedDict):
    """Identity returned by the UniFi OS system endpoint."""

    mac: str
    name: NotRequired[str]
    directConnectDomain: NotRequired[str]


@dataclass
class _SystemRequest(ApiRequest):
    """A request to the console rather than the Network application."""

    method: str = "get"
    path: str = "/api/system"

    def __post_init__(self) -> None:
        """Keep the console request restricted to its system endpoint."""
        if self.path != "/api/system":
            raise ValueError("System request path must be '/api/system'")


class _ConsoleConnectivity(Connectivity):
    """Use the shared API-key transport at the console root."""

    @property
    def base_url(self) -> str:
        """Return the console URL without a Network application prefix."""
        return self.config.url


class Console:
    """UniFi OS console API, independent of Network site selection."""

    def __init__(self, config: Configuration) -> None:
        """Initialize the console client."""
        self._connectivity = _ConsoleConnectivity(config)

    async def get_info(self) -> ConsoleInfo:
        """Return console identity; raise EndpointNotFound on non-UniFi OS hosts."""
        response = await self._connectivity.request(_SystemRequest())
        if not response["data"]:
            raise ResponseError("Console system response is empty")
        info = response["data"][0]
        if not isinstance(info.get("mac"), str) or not info["mac"]:
            raise ResponseError("Console system response has no MAC address")
        return cast("ConsoleInfo", info)
