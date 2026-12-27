"""Read a UniFi OS console's identity using an API key."""

from http import HTTPStatus

from ..errors import (
    AiounifiException,
    BadGateway,
    EndpointNotFound,
    Forbidden,
    RequestError,
    ResponseError,
    ServiceUnavailable,
    Unauthorized,
)
from ..models.configuration import Configuration
from ..models.console import ConsoleInfo, ConsoleInfoRequest
from .connectivity import request_http

STATUS_EXCEPTION_MAP: dict[int, type[AiounifiException]] = {
    HTTPStatus.UNAUTHORIZED: Unauthorized,
    HTTPStatus.FORBIDDEN: Forbidden,
    HTTPStatus.NOT_FOUND: EndpointNotFound,
    HTTPStatus.BAD_GATEWAY: BadGateway,
    HTTPStatus.SERVICE_UNAVAILABLE: ServiceUnavailable,
}


class Console:
    """Singleton console API, independent of Network site selection."""

    def __init__(self, config: Configuration) -> None:
        """Initialize the console client."""
        self.config = config

    async def get_info(self) -> ConsoleInfo:
        """Read console identity with one request and no automatic retries."""
        api_key = (self.config.api_key or "").strip()
        if not api_key:
            raise RequestError("An api_key is required for console requests")
        api_request = ConsoleInfoRequest()
        response = await request_http(
            self.config,
            api_request.method,
            f"{self.config.url}{api_request.path}",
            headers={"Accept": "application/json", "X-API-KEY": api_key},
        )
        if response.status != HTTPStatus.OK:
            exception_type = STATUS_EXCEPTION_MAP.get(response.status, ResponseError)
            raise exception_type(
                f"Console system request returned HTTP {response.status}"
            )
        return api_request.decode(response.body)
