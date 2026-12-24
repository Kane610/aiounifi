"""Backups interface."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiounifi.models.backup import ConsoleBackupRequest, NetworkBackupRequest

if TYPE_CHECKING:
    from ..controller import Controller
    from ..models.api import TypedApiResponse


class Backups:
    """Represents the backup interface.

    The console and the Network application are separate APIs and are kept
    as separate methods.
    """

    def __init__(self, controller: Controller) -> None:
        """Initialize backups interface."""
        self.controller = controller

    async def create_console_backup(self) -> None:
        """Create a UniFi OS console backup, including the console's users.

        Stored in the console's local storage. Requires a Super Admin account,
        other accounts are refused with `Forbidden`.

        UniFi OS only. On classic controllers use `create_network_backup`.
        """
        await self.controller.request(ConsoleBackupRequest.create())

    async def create_network_backup(self) -> TypedApiResponse:
        """Create a UniFi Network application backup.

        The response data holds the url of the backup file.
        """
        return await self.controller.request(NetworkBackupRequest.create())
