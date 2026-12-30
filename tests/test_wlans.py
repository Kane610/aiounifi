"""Test wlan configuration API.

pytest --cov-report term-missing --cov=aiounifi.wlan tests/test_wlans.py
"""

from copy import deepcopy

import pytest

from aiounifi.errors import ServiceUnavailable
from aiounifi.models.wlan import (
    WlanChangePasswordRequest,
    WlanEnableRequest,
    wlan_qr_code,
)

from .fixtures import WLANS

WLAN_URL = "https://host:8443/api/s/default/rest/wlanconf"


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param({"name": "Missing ID", "enabled": True}, id="missing-id"),
        pytest.param({"_id": " ", "name": "Blank ID", "enabled": True}, id="blank-id"),
        pytest.param(
            {"_id": 123, "name": "Numeric ID", "enabled": True}, id="numeric-id"
        ),
        pytest.param({"_id": WLANS[0]["_id"]}, id="id-only"),
        pytest.param({"_id": WLANS[0]["_id"], "enabled": True}, id="missing-name"),
        pytest.param({**WLANS[0], "name": 123}, id="numeric-name"),
        pytest.param(
            {"_id": WLANS[0]["_id"], "name": WLANS[0]["name"]}, id="missing-enabled"
        ),
        pytest.param({**WLANS[0], "enabled": "false"}, id="string-enabled"),
        pytest.param(None, id="non-object"),
    ],
)
async def test_partial_wlan_refresh_preserves_valid_data(
    mock_aioresponse, unifi_controller, malformed
):
    """A bad row must not corrupt a known WLAN or block a valid update."""
    wlans = unifi_controller.wlans
    cached, changed = WLANS
    mock_aioresponse.get(WLAN_URL, payload={"data": WLANS})
    await wlans.update()
    mock_aioresponse.get(
        WLAN_URL, payload={"data": [malformed, {**changed, "name": "Renamed"}]}
    )
    await wlans.update()

    assert wlans[changed["_id"]].name == "Renamed"
    assert wlans[changed["_id"]].enabled is False
    assert set(wlans) == {cached["_id"], changed["_id"]}
    assert wlans[cached["_id"]].name == cached["name"]
    assert wlans[cached["_id"]].enabled is True


@pytest.mark.parametrize("payload", [{}, {"data": []}], ids=["missing", "empty"])
async def test_empty_refresh_keeps_cached_wlan(
    mock_aioresponse, unifi_controller, payload
):
    """An empty response must not evict previously discovered WLANs."""
    wlans = unifi_controller.wlans
    mock_aioresponse.get(WLAN_URL, payload={"data": [WLANS[0]]})
    await wlans.update()
    mock_aioresponse.get(WLAN_URL, payload=payload)
    await wlans.update()

    assert wlans[WLANS[0]["_id"]].name == WLANS[0]["name"]


async def test_failed_refresh_keeps_cached_wlan(mock_aioresponse, unifi_controller):
    """Preserve cached WLANs without hiding the failed request."""
    wlans = unifi_controller.wlans
    mock_aioresponse.get(WLAN_URL, payload={"data": [WLANS[0]]})
    await wlans.update()
    mock_aioresponse.get(WLAN_URL, status=503, payload={"data": [WLANS[1]]})
    with pytest.raises(ServiceUnavailable, match="503"):
        await wlans.update()

    assert set(wlans) == {WLANS[0]["_id"]}


async def test_wlan_inventory_excludes_cached_ids(mock_aioresponse, unifi_controller):
    """A refresh reports only listed IDs without evicting other cached WLANs."""
    wlans = unifi_controller.wlans
    first, second = WLANS
    mock_aioresponse.get(WLAN_URL, payload={"data": WLANS})
    original = await wlans.update_inventory()
    mock_aioresponse.get(WLAN_URL, payload={"data": [second]})
    current = await wlans.update_inventory()

    assert original.complete
    assert original.ids == {first["_id"], second["_id"]}
    assert current.complete
    assert current.ids == {second["_id"]}
    assert wlans[first["_id"]].name == first["name"]


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing"),
        pytest.param({"data": []}, id="empty"),
        pytest.param({"data": None}, id="null"),
        pytest.param({"data": WLANS[0]}, id="not-a-list"),
        pytest.param({"data": [None, {}]}, id="no-valid-rows"),
    ],
)
async def test_unusable_wlan_inventory(mock_aioresponse, unifi_controller, payload):
    """No usable rows means no fresh IDs even with a populated cache."""
    wlans = unifi_controller.wlans
    mock_aioresponse.get(WLAN_URL, payload={"data": WLANS})
    await wlans.update()
    mock_aioresponse.get(WLAN_URL, payload=payload)
    inventory = await wlans.update_inventory()

    assert not inventory.complete
    assert not inventory.ids
    assert set(wlans) == {wlan["_id"] for wlan in WLANS}


@pytest.mark.parametrize(
    "bad_row",
    [
        pytest.param({"name": "Missing ID", "enabled": True}, id="missing-id"),
        pytest.param({"_id": WLANS[0]["_id"]}, id="missing-fields"),
        pytest.param(WLANS[1], id="duplicate-id"),
    ],
)
async def test_partial_wlan_inventory(mock_aioresponse, unifi_controller, bad_row):
    """Keep usable IDs but do not report a partial list as complete."""
    wlans = unifi_controller.wlans
    mock_aioresponse.get(WLAN_URL, payload={"data": [bad_row, WLANS[1]]})
    inventory = await wlans.update_inventory()

    assert not inventory.complete
    assert inventory.ids == {WLANS[1]["_id"]}
    assert wlans[WLANS[1]["_id"]].enabled is False


async def test_wlan_inventory_request_failure(mock_aioresponse, unifi_controller):
    """A failed request cannot return an earlier successful inventory."""
    wlans = unifi_controller.wlans
    mock_aioresponse.get(WLAN_URL, payload={"data": WLANS})
    await wlans.update_inventory()
    mock_aioresponse.get(WLAN_URL, status=503)
    with pytest.raises(ServiceUnavailable):
        await wlans.update_inventory()

    assert set(wlans) == {wlan["_id"] for wlan in WLANS}


async def test_wlan_password_change(
    mock_aioresponse, unifi_controller, unifi_called_with
):
    """Test changing Wlan password."""
    mock_aioresponse.put(
        "https://host:8443/api/s/default/rest/wlanconf/123", payload={}
    )

    await unifi_controller.request(WlanChangePasswordRequest.create("123", "456"))

    assert unifi_called_with(
        "put",
        "/api/s/default/rest/wlanconf/123",
        json={"x_passphrase": "456"},
    )


@pytest.mark.parametrize("enable", [True, False])
async def test_wlan_enable(
    mock_aioresponse, unifi_controller, unifi_called_with, enable
):
    """Test that wlan can be enabled and disabled."""
    mock_aioresponse.put(
        "https://host:8443/api/s/default/rest/wlanconf/123", payload={}
    )

    await unifi_controller.request(WlanEnableRequest.create("123", enable))

    assert unifi_called_with(
        "put",
        "/api/s/default/rest/wlanconf/123",
        json={"enabled": enable},
    )


def test_wlan_qr_code():
    """Test that wlan can be enabled and disabled."""
    assert wlan_qr_code("ssid", "passphrase") == (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x84\x00\x00\x00"
        b"\x84\x01\x00\x00\x00\x00y?\xbe\n\x00\x00\x00\xc4IDATx\xda\xedV\xcb"
        b"\r\xc3P\x0cB]\xc0\xfbo\xc9\x06\x14\xfcri\x0fUUz\x8c\xf3\xd1\x93\xa5"
        b" \x8c\xb1\x15\xe8-\x88;\xf3\x9a\x010\x1cir\x10\x1fx\x8fo2\xc6\t\x84"
        b"\x86\xd7\xa1\xc0\xc1\x0c\x91\xb7\xef\x12\x07\xe1\xf2\x07\x9c\x81\xa6"
        b"\xc6\xd1\xaac\xa0N\x9f\xb4i\xa3\xec\xd7F\xc8\x1c'\xfc\xce\xe7\xb8H"
        b"\xe7)p\\LB\xe8t>U\x81\xeb\xa2\x02\x87\x80\xb9\x0c\x99\xbb\xe9;\x07V"
        b"\xc8 \x8bZ\xe8c\xf7D\x1djJ>\t\xee\xd5\xe0\xf8\xe3\xdd\x1a.L\xd5|\xb9M{"
        b"\x9e\xda\xcff\xe2\x9a:\x9c%\xc2k\xe8\xcby\xdf\xa5!\xf4\xfb\xd0^\x8eL5"
        b"\x0e\xd7\xd7\xa3\x9e\xcf\x8eG\xabO\xbcc\x8d\xfa}\x98\xbe\xb3\xdb\xab"
        b"\xf7_\xc1\x87\xcc\x13u:\xfe\x00\xeaq\xcby\x00\x00\x00\x00IEND\xaeB`\x82"
    )


@pytest.mark.usefixtures("_mock_endpoints")
async def test_no_wlans(unifi_controller, unifi_called_with):
    """Test that no ports also work."""
    wlans = unifi_controller.wlans
    await wlans.update()

    assert unifi_called_with("get", "/api/s/default/rest/wlanconf")
    assert len(wlans.values()) == 0


@pytest.mark.parametrize("wlan_payload", [WLANS])
@pytest.mark.usefixtures("_mock_endpoints")
async def test_wlans(mock_aioresponse, unifi_controller, unifi_called_with):
    """Test that different types of ports work."""
    wlans = unifi_controller.wlans
    await wlans.update()
    assert len(wlans.values()) == 2

    wlan = wlans["012345678910111213141516"]
    assert wlan.id == "012345678910111213141516"
    assert wlan.bc_filter_enabled is False
    assert wlan.bc_filter_list == []
    assert wlan.dtim_mode == "default"
    assert wlan.dtim_na == 1
    assert wlan.dtim_ng == 1
    assert wlan.enabled is True
    assert wlan.group_rekey == 3600
    assert wlan.hide_ssid is None
    assert wlan.is_guest is None
    assert wlan.mac_filter_enabled is False
    assert wlan.mac_filter_list == []
    assert wlan.mac_filter_policy == "allow"
    assert wlan.minrate_na_advertising_rates is False
    assert wlan.minrate_na_beacon_rate_kbps == 6000
    assert wlan.minrate_na_data_rate_kbps == 6000
    assert wlan.minrate_na_enabled is False
    assert wlan.minrate_na_mgmt_rate_kbps == 6000
    assert wlan.minrate_ng_advertising_rates is False
    assert wlan.minrate_ng_beacon_rate_kbps == 1000
    assert wlan.minrate_ng_cck_rates_enabled is None
    assert wlan.minrate_ng_data_rate_kbps == 1000
    assert wlan.minrate_ng_enabled is False
    assert wlan.minrate_ng_mgmt_rate_kbps == 1000
    assert wlan.name == "SSID 1"
    assert wlan.name_combine_enabled is None
    assert wlan.name_combine_suffix is None
    assert wlan.no2ghz_oui is False
    assert wlan.schedule == []
    assert wlan.security == "wpapsk"
    assert wlan.site_id == "5a32aa4ee4b0412345678910"
    assert wlan.usergroup_id == "012345678910111213141518"
    assert wlan.wep_idx == 1
    assert wlan.wlangroup_id == "012345678910111213141519"
    assert wlan.wpa_enc == "ccmp"
    assert wlan.wpa_mode == "wpa2"
    assert wlan.x_iapp_key == "01234567891011121314151617181920"
    assert wlan.x_passphrase == "password in clear text"

    mock_aioresponse.put(
        "https://host:8443/api/s/default/rest/wlanconf/012345678910111213141516",
        payload={},
        repeat=True,
    )

    await wlans.enable(wlan)
    assert unifi_called_with(
        "put",
        "/api/s/default/rest/wlanconf/012345678910111213141516",
        json={"enabled": True},
    )

    await wlans.disable(wlan)
    assert unifi_called_with(
        "put",
        "/api/s/default/rest/wlanconf/012345678910111213141516",
        json={"enabled": False},
    )

    assert wlans.generate_wlan_qr_code(wlan) == (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x94\x00\x00\x00"
        b"\x94\x01\x00\x00\x00\x00]G=y\x00\x00\x00\xf6IDATx\xda\xed\x96A\x0eBA"
        b"\x08C\x89\x17\xe0\xfe\xb7\xec\r\xb0\x0f\xbf+7\xeat\xf9\tF2\x8b\xa6C"
        b"\x99\xf2k>Bu\x9f\xfdrVU-\xd7\xad\xa6\x1c=\xea3\xbe=3^;\xcbX.(\xcf\xf1"
        b"\xaa\xdb<\x0bD\x97\x11\xbc\x92\xda\x19\xc3\x1b2\xc5\xcf\tL\x87\xfa\x87"
        b"\xa8WD\xf4}\x85\xd9\xbdg\xe8\x98_oj\xac\x8a\xce\xf1\x04\xd2\x12\xe4\xc6"
        b"\x13\xb8\xaf\x87YL\x0c\x1c\x13\xfc\x9c\xfe\r\x03\xa8\x80\x1e\xed\x16"
        b"\xc2\xcf#my\xcf\xf9\xb9i\x0c\x1f\x0c\x13\xfd\x83\x95\x83\xfei\x02\xfc"
        b"\x06\x98\xebq$\xf4h\xac\xa5\xf1\xc0\xa6\x87\xe7\xf3\x8c\x11\xec\x8d"
        b"\x97j\x84_\xa31\x033\x11=\x10Y\xafG\x9c\xf0+1~\x06\\{\x89\xf8\x0b@"
        b"\x97\xadf\xfc\x0f)\x84(\x13\xf1\xe7\x15\x99?e\xf6\xc7\x1a\x0cL'\xb5"
        b"\xdfj\xfd9\xc6\x8f\xb7\xe1\x0eVMp\xbf\xad#\x84\xf6\x1b\xec\x06\xdf"
        b"\x0f\xed\xb7\xfb;\xf1\xaf\xb3'\x1b6\x8f;\x0f\x90\xd4i\x00\x00\x00"
        b"\x00IEND\xaeB`\x82"
    )

    wlan = wlans["123456789101112161415160"]
    assert wlan.hide_ssid is True

    assert wlans.generate_wlan_qr_code(wlan) == (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x94\x00\x00\x00\x94"
        b"\x01\x00\x00\x00\x00]G=y\x00\x00\x00\xfbIDATx\xda\xedV1\x8e\x041\x0cB"
        b"\xf7\x01\xff\xff\x97\xfc\xc0\x07\xe4\xae\xdafwC9QFc\xa5@`c'\xd8\x97E<g"
        b"\x9f\x9c\x01\x18rw8\x0e\x97?x]\xef\x9e\to\xb4\x05\x03\x05\x0e\xef\xf10"
        b"\xa2\xb6\x18$\xac\xe0\tE\x9a\xa7\x86\xb7\xf9\x97\xf8i\x8f\xabQ\xca\x9f"
        b"\x8b\xfa\xb7*\xf5=\xbe\x11\xbb\x7f\x0f]\xf3\x13/!rA\xfb\xf0\x16\x8f\xd6"
        b"\xc8\xe4P\x8a\xb7P\x0f\x1cn\xe3\x7fA\xef\xa4\xdd\xb86 \x1b~Q\xff\nLp\x96~"
        b"\x8f\x17\xf7m\x186\xf2\xa7\xcf\xde3=n\x81\x9f)I\xb29N\xa3\x1ei\x0c\xb3"
        b"\x13\x1c\x0b\xf5\x80\x85\xba\xe5\xe8\xb8\xc0\x0fg\xc3\x86\xa9\xe8\x85\xbb"
        b"\xc3\xa9\xcb\x88\xb9\xc63-\xdf!\x994[\x99/\xd6\x89t\xf0v\xe6\xdf\xa6\x81"
        b"\xa7\x817G\xf2\xe9\xbcJ}c@$\x7f\xdb\xc2C\xe63J\xf7o\xfaW\x19\x04:\xf9\xcb"
        b"\x05\xec\x07\x07[\xf55\xbb\xcc\x86\x8a\xff\x9ew\xe2\x97g\xbf\xb5'\x96\xf7"
        b"\xce\xe4\xc7\xe6\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_wlan_qr_code_with_styling():
    """Test WLAN QR code can be customized with dark/light and border."""
    default_qr = wlan_qr_code("ssid", "passphrase")
    inverted_qr = wlan_qr_code("ssid", "passphrase", dark="#ffffff", light="#000000")
    no_border_qr = wlan_qr_code(
        "ssid", "passphrase", dark="#ffffff", light=None, border=0
    )

    assert default_qr.startswith(b"\x89PNG")
    assert inverted_qr.startswith(b"\x89PNG")
    assert no_border_qr.startswith(b"\x89PNG")
    assert default_qr != inverted_qr
    assert default_qr != no_border_qr


@pytest.mark.parametrize("wlan_payload", [WLANS])
@pytest.mark.usefixtures("_mock_endpoints")
async def test_generate_wlan_qr_code_with_options(unifi_controller):
    """Test interface QR generation with optional style parameters."""
    wlans = unifi_controller.wlans
    await wlans.update()
    wlan = wlans["012345678910111213141516"]

    qr_custom = wlans.generate_wlan_qr_code(
        wlan, dark="#ffffff", light="#000000", border=0
    )
    assert qr_custom.startswith(b"\x89PNG")


@pytest.mark.parametrize("wlan_payload", [WLANS])
@pytest.mark.usefixtures("_mock_endpoints")
async def test_wlan_websocket_add_update_and_delete(unifi_controller, new_ws_data_fn):
    """Test that wlanconf messages add, update and remove the WLAN."""
    wlans = unifi_controller.wlans
    await wlans.update()

    wlan = deepcopy(WLANS[0]) | {"_id": "6ad90e488de1f9181661a0a1", "name": "IoT"}
    new_ws_data_fn({"meta": {"message": "wlanconf:add"}, "data": [wlan]})
    assert wlans[wlan["_id"]].name == "IoT"

    wlan["name"] = "IoT 2"
    new_ws_data_fn({"meta": {"message": "wlanconf:sync"}, "data": [wlan]})
    assert wlans[wlan["_id"]].name == "IoT 2"

    new_ws_data_fn({"meta": {"message": "wlanconf:delete"}, "data": [wlan]})
    assert wlan["_id"] not in wlans
    assert len(wlans.values()) == 2
