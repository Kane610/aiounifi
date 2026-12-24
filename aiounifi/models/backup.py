"""UniFi backup models."""

from dataclasses import dataclass
from typing import Self

from .api import ApiRequest


@dataclass
class ConsoleBackupRequest(ApiRequest):
    """Request object for creating a UniFi OS console backup.

    The backup includes the UniFi OS users and settings next to the
    applications. It is created on the console itself, not on the
    UniFi Network application behind /proxy/network, and needs a user with
    the Super Admin role.

    UniFi OS only, classic controllers do not have this endpoint.
    """

    @classmethod
    def create(cls) -> Self:
        """Create console backup request, stored in the console's local storage."""
        return cls(method="post", path="/backup/now?destination=local")

    def full_path(self, site: str, is_unifi_os: bool) -> str:
        """Url to the console, outside of the UniFi Network proxy."""
        return f"/api{self.path}"


@dataclass
class NetworkBackupRequest(ApiRequest):
    """Request object for creating a UniFi Network application backup."""

    @classmethod
    def create(cls) -> Self:
        """Create Network backup request of settings only, without statistics."""
        return cls(
            method="post", path="/cmd/backup", data={"cmd": "backup", "days": -1}
        )
