"""WLANs as part of a UniFi network."""

from typing import override

from ..models.api import TypedApiResponse
from ..models.message import MessageKey
from ..models.wlan import (
    Wlan,
    WlanEnableRequest,
    WlanInventory,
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
        """Refresh usable WLANs without evicting cached entries."""
        await self._refresh()

    async def update_inventory(self) -> WlanInventory:
        """Refresh the cache and report only IDs seen in this response.

        Valid rows are applied even if the list is incomplete. Request errors
        propagate rather than returning an inventory from cached data.
        """
        ids: set[str] = set()
        row_count = await self._refresh(ids)
        return WlanInventory(
            ids=frozenset(ids), complete=bool(ids) and len(ids) == row_count
        )

    async def _refresh(self, ids: set[str] | None = None) -> int:
        """Cache usable WLANs and return the row count before filtering."""
        response = await self.controller.request(self.api_request)
        rows = response.get("data")
        if not isinstance(rows, list):
            return 0

        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(wlan_id := row.get("_id"), str)
                or not wlan_id.strip()
                or not isinstance(row.get("name"), str)
                or not isinstance(row.get("enabled"), bool)
            ):
                continue
            self.process_item(row)
            if ids is not None:
                ids.add(wlan_id)

        return len(rows)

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
