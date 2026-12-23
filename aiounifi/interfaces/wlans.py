"""WLANs as part of a UniFi network."""

from typing import Any, override

from ..models.api import ApiInventory, TypedApiResponse
from ..models.message import MessageKey
from ..models.wlan import (
    Wlan,
    WlanEnableRequest,
    WlanListRequest,
    wlan_qr_code,
)
from .api_handlers import APIHandler


class Wlans(APIHandler[Wlan]):
    """Represents WLAN configurations."""

    obj_id_key = "_id"
    item_cls = Wlan
    process_messages = (MessageKey.WLAN_CONF_ADDED, MessageKey.WLAN_CONF_UPDATED)
    remove_messages = (MessageKey.WLAN_CONF_DELETED,)
    api_request = WlanListRequest.create()

    @override
    async def update(self) -> None:
        """Refresh usable WLANs without collecting IDs."""
        await self._refresh_list(self._valid_item)

    async def update_inventory(self) -> ApiInventory:
        """Refresh WLANs and report only IDs listed in this response."""
        return await self._update_inventory(self._valid_item)

    @staticmethod
    def _valid_item(raw: dict[str, Any]) -> bool:
        """Check fields required for WLAN inventory."""
        return isinstance(raw.get("name"), str) and isinstance(raw.get("enabled"), bool)

    async def enable(self, wlan: Wlan) -> TypedApiResponse:
        """Block client from controller."""
        return await self.controller.request(
            WlanEnableRequest.create(wlan.id, enable=True)
        )

    async def disable(self, wlan: Wlan) -> TypedApiResponse:
        """Unblock client from controller."""
        return await self.controller.request(
            WlanEnableRequest.create(wlan.id, enable=False)
        )

    def generate_wlan_qr_code(
        self,
        wlan: Wlan,
        dark: str | None = None,
        light: str | None = None,
        border: int | None = None,
    ) -> bytes:
        """Generate QR code based on WLAN properties."""
        return wlan_qr_code(
            wlan.name,
            wlan.x_passphrase,
            hidden=wlan.hide_ssid is True,
            dark=dark,
            light=light,
            border=border,
        )
