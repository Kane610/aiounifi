"""UniFi OS console information request and response."""

from typing import ClassVar, NotRequired, TypedDict, cast

import orjson

from ..errors import ResponseError


class ConsoleInfo(TypedDict):
    """Identity returned by the UniFi OS system endpoint."""

    mac: str
    name: NotRequired[str]
    directConnectDomain: NotRequired[str]


class ConsoleInfoRequest:
    """Read the console's unwrapped system-information object."""

    method: ClassVar[str] = "get"
    path: ClassVar[str] = "/api/system"

    def decode(self, raw: bytes) -> ConsoleInfo:
        """Require a console object with a nonempty MAC address."""
        try:
            info = orjson.loads(raw)
        except orjson.JSONDecodeError as err:
            raise ResponseError("Console system response is not valid JSON") from err
        if (
            not isinstance(info, dict)
            or not isinstance(info.get("mac"), str)
            or not info["mac"].strip()
        ):
            raise ResponseError("Console system response has no MAC address")
        for field in ("name", "directConnectDomain"):
            if field in info and not isinstance(info[field], str):
                raise ResponseError(f"Console system response has invalid {field}")
        return cast(ConsoleInfo, info)
