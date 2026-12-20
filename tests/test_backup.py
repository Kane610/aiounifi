"""Test backup requests.

pytest --cov-report term-missing --cov=aiounifi.models.backup tests/test_backup.py
"""

from collections.abc import Callable

from aioresponses import aioresponses
import pytest

from aiounifi.controller import Controller
from aiounifi.models.backup import ConsoleBackupRequest, NetworkBackupRequest


@pytest.mark.parametrize("is_unifi_os", [True, False])
@pytest.mark.asyncio
async def test_console_backup_request(
    mock_aioresponse: aioresponses,
    unifi_controller: Controller,
    unifi_called_with: Callable[..., bool],
    is_unifi_os: bool,
) -> None:
    """Test console backup is addressed to the console, outside of the proxy."""
    mock_aioresponse.post(
        "https://host:8443/api/backup/now?destination=local", status=204
    )
    unifi_controller.connectivity.is_unifi_os = is_unifi_os
    await unifi_controller.request(ConsoleBackupRequest.create())
    assert unifi_called_with("post", "/api/backup/now")


@pytest.mark.parametrize(
    ("is_unifi_os", "url"),
    [
        (True, "https://host:8443/proxy/network/api/s/default/cmd/backup"),
        (False, "https://host:8443/api/s/default/cmd/backup"),
    ],
)
@pytest.mark.asyncio
async def test_network_backup_request(
    mock_aioresponse: aioresponses,
    unifi_controller: Controller,
    unifi_called_with: Callable[..., bool],
    is_unifi_os: bool,
    url: str,
) -> None:
    """Test Network backup is a command to the Network application."""
    mock_aioresponse.post(url, payload={"meta": {"rc": "ok"}, "data": []})
    unifi_controller.connectivity.is_unifi_os = is_unifi_os
    await unifi_controller.request(NetworkBackupRequest.create())
    assert unifi_called_with(
        "post", "/api/s/default/cmd/backup", json={"cmd": "backup", "days": -1}
    )


@pytest.mark.asyncio
async def test_backups_interface_console(
    mock_aioresponse: aioresponses,
    unifi_controller: Controller,
    unifi_called_with: Callable[..., bool],
) -> None:
    """Test the console backup method."""
    mock_aioresponse.post(
        "https://host:8443/api/backup/now?destination=local", status=204
    )
    unifi_controller.connectivity.is_unifi_os = True
    assert await unifi_controller.backups.create_console_backup() is None
    assert unifi_called_with("post", "/api/backup/now")


@pytest.mark.asyncio
async def test_backups_interface_network(
    mock_aioresponse: aioresponses,
    unifi_controller: Controller,
    unifi_called_with: Callable[..., bool],
) -> None:
    """Test the Network backup method returns the response with the file url."""
    mock_aioresponse.post(
        "https://host:8443/proxy/network/api/s/default/cmd/backup",
        payload={"meta": {"rc": "ok"}, "data": [{"url": "/dl/backup/1.2.3.unf"}]},
    )
    unifi_controller.connectivity.is_unifi_os = True
    response = await unifi_controller.backups.create_network_backup()
    assert response["data"] == [{"url": "/dl/backup/1.2.3.unf"}]
    assert unifi_called_with(
        "post", "/api/s/default/cmd/backup", json={"cmd": "backup", "days": -1}
    )
