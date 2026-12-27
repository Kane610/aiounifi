"""Test controller.

pytest --cov-report term-missing --cov=aiounifi.controller tests/test_controller.py
"""

from collections.abc import AsyncIterator
import logging
import ssl
from unittest.mock import Mock, patch

from aiohttp import ClientSession, WSMessage, WSMsgType, client_exceptions, web
from aiohttp.client_reqrep import ConnectionKey
import pytest
import trustme
from yarl import URL

from aiounifi import (
    AiounifiException,
    ApplicationNotReady,
    BadGateway,
    CertificateError,
    EndpointNotFound,
    Forbidden,
    LoginRequired,
    NoPermission,
    RequestError,
    ResponseError,
    ServiceUnavailable,
    TwoFaTokenRequired,
    Unauthorized,
)
from aiounifi.controller import Controller
from aiounifi.errors import AuthenticationRateLimitError, WebsocketError
from aiounifi.interfaces.connectivity import _redact
from aiounifi.models.api import ApiRequest, ApiRequestV2
from aiounifi.models.configuration import Configuration
from aiounifi.models.wlan import WlanChangePasswordRequest

from .fixtures import LOGIN_UNIFIOS_JSON_RESPONSE, SITE_RESPONSE, TOTP_SECRET

EMPTY_RESPONSE = {"meta": {"rc": "ok"}, "data": []}


class MockWebSocketConnection:
    """Async context manager and iterator for websocket messages."""

    def __init__(self, messages: list[WSMessage]) -> None:
        """Store the messages to yield."""
        self.messages = messages

    async def __aenter__(self) -> "MockWebSocketConnection":
        """Return this connection as a context manager."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Finish the websocket context."""
        return None

    def __aiter__(self) -> AsyncIterator[WSMessage]:
        """Return an asynchronous iterator over the messages."""
        return self._iterate_messages()

    async def _iterate_messages(self) -> AsyncIterator[WSMessage]:
        for message in self.messages:
            yield message


@pytest.mark.parametrize("is_unifi_os", [True, False])
async def test_check_unifi(
    mock_aioresponse, unifi_controller, unifi_called_with, is_unifi_os
):
    """Test validating if controller is hosted on UniFi OS."""
    if is_unifi_os:
        mock_aioresponse.get(
            "https://host:8443",
            content_type="text/html",
            headers={"x-csrf-token": "012"},
        )
    else:
        mock_aioresponse.get(
            "https://host:8443",
            content_type="application/octet-stream",
            status=302,
        )
    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os is is_unifi_os
    assert unifi_called_with("get", "", allow_redirects=False)


@pytest.mark.parametrize("is_unifi_os", [True, False])
async def test_login(
    mock_aioresponse, unifi_controller, unifi_called_with, is_unifi_os
):
    """Test logging in to controller."""
    if is_unifi_os:
        mock_aioresponse.get(
            "https://host:8443",
            content_type="text/html",
            headers={"x-csrf-token": "012"},
        )
        mock_aioresponse.post(
            "https://host:8443/api/auth/login",
            payload=LOGIN_UNIFIOS_JSON_RESPONSE,
            headers={"x-csrf-token": "123"},
            content_type="application/json",
        )
        await unifi_controller.connectivity.login()
        assert unifi_called_with(
            "post",
            "/api/auth/login",
            json={"username": "user", "password": "pass", "rememberMe": True},
        )
    else:
        mock_aioresponse.post(
            "https://host:8443/api/login",
            payload={"meta": {"rc": "ok"}, "data": []},
            content_type="application/json",
        )
        await unifi_controller.connectivity.login()
        assert unifi_called_with(
            "post",
            "/api/login",
            json={"username": "user", "password": "pass", "rememberMe": True},
        )


@pytest.mark.parametrize("is_unifi_os", [True, False])
async def test_controller_login(
    mock_aioresponse, unifi_controller, unifi_called_with, is_unifi_os
):
    """Test logging in to controller."""
    if is_unifi_os:
        mock_aioresponse.get(
            "https://host:8443",
            content_type="text/html",
            headers={"x-csrf-token": "012"},
        )
        mock_aioresponse.post(
            "https://host:8443/api/auth/login",
            payload=LOGIN_UNIFIOS_JSON_RESPONSE,
            headers={"x-csrf-token": "123", "Set-Cookie": "456"},
            content_type="application/json",
        )
        await unifi_controller.login()
        assert unifi_called_with(
            "post",
            "/api/auth/login",
            json={"username": "user", "password": "pass", "rememberMe": True},
        )
    else:
        mock_aioresponse.get(
            "https://host:8443", content_type="application/octet-stream", status=302
        )
        mock_aioresponse.post(
            "https://host:8443/api/login",
            payload={"meta": {"rc": "ok"}, "data": []},
        )
        await unifi_controller.login()
        assert unifi_called_with(
            "post",
            "/api/login",
            json={"username": "user", "password": "pass", "rememberMe": True},
        )
    assert unifi_called_with("get", "", allow_redirects=False)


async def test_relogin_success(mock_aioresponse, unifi_controller):
    """Test controller communicating with a UniFi OS controller with retries."""
    mock_aioresponse.get(
        "https://host:8443",
        body="<html>",
        headers={"x-csrf-token": "012"},
        content_type="text/html",
        status=200,
    )

    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os

    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        content_type="application/json",
        headers={"x-csrf-token": "123"},
        status=200,
    )

    await unifi_controller.connectivity.login()

    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/sta",
        payload=EMPTY_RESPONSE,
        content_type="application/json",
        status=200,
    )
    await unifi_controller.clients.update()

    # After a login failure we retry once
    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/device",
        body="<html>AUTH FAILED</html>",
        content_type="text/html",
        status=401,
    )

    mock_aioresponse.get(
        "https://host:8443",
        body="<html>",
        headers={"x-csrf-token": "012"},
        content_type="text/html",
        status=200,
    )
    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        headers={"x-csrf-token": "563"},
        content_type="application/json",
        status=200,
    )
    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/device",
        payload=EMPTY_RESPONSE,
        content_type="application/json",
        status=200,
    )

    await unifi_controller.devices.update()


async def test_relogin_once_per_interval(mock_aioresponse, unifi_controller):
    """Verify requests that keep getting 401 log in again once per interval."""
    unifi_controller.connectivity.can_retry_login = True
    url = "https://host:8443/api/s/default/test"
    mock_aioresponse.get(url, status=401, repeat=True)
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "ok"}, "data": []},
        repeat=True,
    )

    def logins() -> int:
        return sum(
            len(calls)
            for (method, _), calls in mock_aioresponse.requests.items()
            if method.upper() == "POST"
        )

    with patch("aiounifi.interfaces.connectivity.monotonic") as monotonic:
        for now, expected_logins in ((1000, 1), (1059, 1), (1060, 2)):
            monotonic.return_value = now
            with pytest.raises(LoginRequired):
                await unifi_controller.connectivity.request(ApiRequest("get", "/test"))
            assert logins() == expected_logins


@pytest.mark.parametrize("host", ["HOST", "host."])
async def test_check_unifi_os_clears_cookies_of_host_as_typed(
    mock_aioresponse, unifi_controller, host
):
    """Verify the jar is cleared for the console however its host is written."""
    jar = unifi_controller.connectivity.config.session.cookie_jar
    jar.update_cookies({"TOKEN": "old"}, URL(f"https://{host}:8443"))
    unifi_controller.connectivity.config.host = host
    mock_aioresponse.get(
        f"https://{host}:8443", body=UNIFI_OS_PAGE, content_type="text/html"
    )

    await unifi_controller.connectivity.check_unifi_os()

    assert unifi_controller.connectivity.is_unifi_os
    assert not list(jar)


@pytest.mark.parametrize(
    ("login_response", "error", "logins_after"),
    [
        (
            {"status": 429, "payload": {"code": "AUTHENTICATION_FAILED_LIMIT_REACHED"}},
            AuthenticationRateLimitError,
            (1, 1, 2),
        ),
        ({"status": 403}, Forbidden, (1, 1, 2)),
        (
            {"payload": {"meta": {"rc": "error", "msg": "api.err.Invalid"}}},
            Unauthorized,
            (1, 1, 1),
        ),
        (
            {
                "payload": {
                    "meta": {"rc": "error", "msg": "api.err.Ubic2faTokenRequired"}
                }
            },
            TwoFaTokenRequired,
            (1, 1, 1),
        ),
        ({"status": 401}, LoginRequired, (2, 3, 3)),
    ],
)
async def test_relogin_after_failed_login(
    mock_aioresponse, unifi_controller, login_response, error, logins_after
):
    """Verify when requests log in again after their login failed.

    Logins are counted after requests at 60 s, 299 s and 300 s.
    """
    connectivity = unifi_controller.connectivity
    connectivity.can_retry_login = True
    mock_aioresponse.get(
        "https://host:8443/api/s/default/test", status=401, repeat=True
    )
    mock_aioresponse.post("https://host:8443/api/login", **login_response, repeat=True)

    def logins() -> int:
        return sum(
            len(calls)
            for (method, _), calls in mock_aioresponse.requests.items()
            if method.upper() == "POST"
        )

    with patch("aiounifi.interfaces.connectivity.monotonic") as monotonic:
        monotonic.return_value = 1000
        with pytest.raises(error):
            await connectivity.request(ApiRequest("get", "/test"))
        for now, expected in zip((1060, 1299, 1300), logins_after, strict=True):
            monotonic.return_value = now
            with pytest.raises((error, LoginRequired)):
                await connectivity.request(ApiRequest("get", "/test"))
            assert logins() == expected


async def test_unifios_relogin_clears_session_cookie(
    mock_aioresponse, unifi_controller
):
    """Verify a UniFi OS login retry does not send the old session cookie."""
    connectivity = unifi_controller.connectivity
    connectivity.is_unifi_os = True
    connectivity.can_retry_login = True
    jar = connectivity.config.session.cookie_jar
    jar.update_cookies({"TOKEN": "old"}, URL("https://host:8443"))
    jar.update_cookies({"TOKEN": "other"}, URL("https://other.example"))
    url = "https://host:8443/proxy/network/api/s/default/test"
    mock_aioresponse.get(url, status=401)
    sent_cookies = []
    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        headers={"x-csrf-token": "123"},
        callback=lambda *args, **kwargs: sent_cookies.append(
            dict(jar.filter_cookies(URL("https://host:8443")))
        ),
    )
    mock_aioresponse.get(url, payload=EMPTY_RESPONSE)

    await connectivity.request(ApiRequest("get", "/test"))

    assert sent_cookies == [{}]
    assert {(cookie["domain"], cookie.value) for cookie in jar} == {
        ("other.example", "other")
    }


async def test_relogin_fails(mock_aioresponse, unifi_controller):
    """Test controller communicating with a UniFi OS controller with retries."""
    mock_aioresponse.get(
        "https://host:8443",
        body="<html>",
        headers={"x-csrf-token": "012"},
        content_type="text/html",
        status=200,
    )

    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os
    assert len(mock_aioresponse.requests) == 1

    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        headers={"x-csrf-token": "123"},
        content_type="application/json",
        status=200,
    )

    await unifi_controller.connectivity.login()

    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/sta",
        payload=EMPTY_RESPONSE,
        content_type="application/json",
        status=200,
    )
    await unifi_controller.clients.update()

    # After a login failure we retry once
    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/device",
        body="<html>AUTH FAILED</html>",
        content_type="text/html",
        status=401,
    )
    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        headers={"x-csrf-token": "456"},
        content_type="application/json",
        status=401,
    )

    with pytest.raises(LoginRequired):
        await unifi_controller.devices.update()

    # After a login failure and retry, we do
    # not retry over and over
    mock_aioresponse.get(
        "https://host:8443/proxy/network/api/s/default/stat/device",
        body="<html>AUTH FAILED</html>",
        content_type="text/html",
        status=401,
    )
    with pytest.raises(LoginRequired):
        await unifi_controller.devices.update()


@pytest.mark.parametrize("site_payload", [SITE_RESPONSE["data"]])
@pytest.mark.usefixtures("_mock_endpoints")
async def test_controller(unifi_controller, unifi_called_with, new_ws_data_fn):
    """Test controller communicating with a non UniFiOS UniFi controller."""
    await unifi_controller.clients.update()
    assert unifi_called_with("get", "/api/s/default/stat/sta")
    assert len(unifi_controller.clients.items()) == 0

    await unifi_controller.clients_all.update()
    assert unifi_called_with("get", "/api/s/default/rest/user")
    assert len(unifi_controller.clients_all.items()) == 0

    await unifi_controller.devices.update()
    assert unifi_called_with("get", "/api/s/default/stat/device")
    assert len(unifi_controller.devices.items()) == 0
    assert len(unifi_controller.outlets.items()) == 0
    assert len(unifi_controller.ports.items()) == 0

    await unifi_controller.dpi_apps.update()
    assert unifi_called_with("get", "/api/s/default/rest/dpiapp")
    assert len(unifi_controller.dpi_apps.items()) == 0

    await unifi_controller.dpi_groups.update()
    assert unifi_called_with("get", "/api/s/default/rest/dpigroup")
    assert len(unifi_controller.dpi_groups.items()) == 0

    await unifi_controller.port_forwarding.update()
    assert unifi_called_with("get", "/api/s/default/rest/portforward")
    assert len(unifi_controller.port_forwarding.items()) == 0

    await unifi_controller.sites.update()
    assert unifi_called_with("get", "/api/self/sites")
    assert len(unifi_controller.sites.items()) == 1

    await unifi_controller.system_information.update()
    assert unifi_called_with("get", "/api/s/default/stat/sysinfo")
    assert len(unifi_controller.system_information.items()) == 0

    await unifi_controller.traffic_routes.update()
    assert unifi_called_with("get", "/v2/api/site/default/trafficroutes")
    assert len(unifi_controller.traffic_routes.items()) == 0

    await unifi_controller.traffic_rules.update()
    assert unifi_called_with("get", "/v2/api/site/default/trafficrules")
    assert len(unifi_controller.traffic_rules.items()) == 0

    await unifi_controller.vouchers.update()
    assert unifi_called_with("get", "/api/s/default/stat/voucher")
    assert len(unifi_controller.vouchers.items()) == 0

    await unifi_controller.wlans.update()
    assert unifi_called_with("get", "/api/s/default/rest/wlanconf")
    assert len(unifi_controller.wlans.items()) == 0


@pytest.mark.parametrize(("is_unifi_os", "site_payload"), [(True, SITE_RESPONSE)])
@pytest.mark.usefixtures("_mock_endpoints")
async def test_unifios_controller(
    mock_aioresponse,
    unifi_controller,
    unifi_called_with,
    new_ws_data_fn,
):
    """Test controller communicating with a UniFi OS controller."""
    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        headers={"x-csrf-token": "123"},
        content_type="application/json",
    )
    await unifi_controller.connectivity.login()

    await unifi_controller.clients.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/s/default/stat/sta",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.devices.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/s/default/stat/device",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.clients_all.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/s/default/rest/user",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.sites.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/self/sites",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.traffic_routes.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/v2/api/site/default/trafficroutes",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.traffic_rules.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/v2/api/site/default/trafficrules",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.vouchers.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/s/default/stat/voucher",
        headers={"x-csrf-token": "123"},
    )
    await unifi_controller.wlans.update()
    assert unifi_called_with(
        "get",
        "/proxy/network/api/s/default/rest/wlanconf",
        headers={"x-csrf-token": "123"},
    )


async def test_unifios_controller_login_html_response(
    mock_aioresponse, unifi_controller, unifi_called_with
):
    """Test controller communicating with a UniFi OS controller text/html response."""
    mock_aioresponse.get(
        "https://host:8443",
        content_type="text/html",
    )
    await unifi_controller.connectivity.check_unifi_os()

    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload="Login Failed: Host starting up",
        content_type="text/html",
    )
    with pytest.raises(ApplicationNotReady):
        await unifi_controller.connectivity.login()


STARTUP_PAGE = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    "<title>UniFi Network - Server status</title>"
    '<base href="/manage/"></head><body>'
    '<p id="appContextStatus">Network application is starting up...</p>'
    "</body></html>"
)


UNIFI_OS_PAGE = (
    '<!DOCTYPE html><html><head><base href="/"><title>UniFi OS</title>'
    "</head><body></body></html>"
)


async def test_check_unifi_os_html_page(mock_aioresponse, unifi_controller):
    """Verify an HTML page without the standalone marker is UniFi OS."""
    mock_aioresponse.get(
        "https://host:8443", body=UNIFI_OS_PAGE, content_type="text/html"
    )
    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os is True


@pytest.mark.parametrize(
    "base_tag",
    [
        '<base href="/manage/">',
        '<base href="/manage/" />',
        "<base href='/manage/'>",
        '<BASE HREF="/manage/">',
    ],
)
async def test_check_unifi_os_standalone_page(
    mock_aioresponse, unifi_controller, base_tag
):
    """Verify a standalone application page is not taken for UniFi OS."""
    unifi_controller.connectivity.is_unifi_os = True
    mock_aioresponse.get(
        "https://host:8443",
        body=STARTUP_PAGE.replace('<base href="/manage/">', base_tag),
        content_type="text/html",
    )
    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os is False


async def test_controller_login_standalone_startup(
    mock_aioresponse, unifi_controller, unifi_called_with
):
    """Verify the standalone start-up page is not taken for UniFi OS."""
    mock_aioresponse.get(
        "https://host:8443",
        body=STARTUP_PAGE,
        content_type="text/html",
        headers={"X-Frame-Options": "DENY"},
    )
    mock_aioresponse.post(
        "https://host:8443/api/login", body=STARTUP_PAGE, content_type="text/html"
    )
    with pytest.raises(ApplicationNotReady):
        await unifi_controller.login()
    assert unifi_controller.connectivity.is_unifi_os is False
    assert not unifi_called_with("post", "/api/auth/login")

    # Once started, the application redirects and login goes to /api/login
    mock_aioresponse.get(
        "https://host:8443", content_type="application/octet-stream", status=302
    )
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "ok"}, "data": []},
        content_type="application/json",
    )
    await unifi_controller.login()
    assert unifi_controller.connectivity.is_unifi_os is False
    assert unifi_called_with(
        "post",
        "/api/login",
        json={"username": "user", "password": "pass", "rememberMe": True},
    )


@pytest.mark.parametrize(
    ("api_request", "path"),
    [
        (ApiRequest, "/api/s/default"),
        (ApiRequestV2, "/v2/api/site/default"),
    ],
)
@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"body": STARTUP_PAGE, "content_type": "text/html"}, ApplicationNotReady),
        ({"body": "not json", "content_type": "application/json"}, RequestError),
    ],
)
async def test_api_request_not_json(
    mock_aioresponse, unifi_controller, api_request, path, response, error
):
    """Verify a response without API data raises instead of returning nothing."""
    mock_aioresponse.get(f"https://host:8443{path}/test", **response)
    with pytest.raises(RequestError) as exc_info:
        await unifi_controller.connectivity.request(api_request("get", "/test"))
    assert type(exc_info.value) is error


@pytest.mark.parametrize(
    ("api_request", "path"),
    [
        (ApiRequest, "/api/s/default"),
        (ApiRequestV2, "/v2/api/site/default"),
    ],
)
@pytest.mark.parametrize(
    "response",
    [
        {
            "status": 405,
            "body": "<html><body>Method Not Allowed</body></html>",
            "content_type": "text/html",
        },
        {"status": 400, "body": b"", "content_type": "application/octet-stream"},
        {"status": 409, "payload": {"code": "CONFLICT"}},
    ],
)
async def test_api_request_error_status(
    mock_aioresponse, unifi_controller, api_request, path, response
):
    """Verify an error status without a known error is not taken for data."""
    mock_aioresponse.delete(f"https://host:8443{path}/test", **response)
    with pytest.raises(ResponseError, match=f"received {response['status']}"):
        await unifi_controller.connectivity.request(api_request("delete", "/test"))


@pytest.mark.parametrize(
    ("api_request", "path"),
    [
        (ApiRequest, "/api/s/default"),
        (ApiRequestV2, "/v2/api/site/default"),
    ],
)
@pytest.mark.parametrize("body", [b"null", b"1", b'"ok"'])
async def test_api_request_bare_json_value(
    mock_aioresponse, unifi_controller, api_request, path, body
):
    """Verify a JSON value that is no object or list raises ResponseError."""
    mock_aioresponse.get(
        f"https://host:8443{path}/test", body=body, content_type="application/json"
    )
    with pytest.raises(ResponseError, match="is not a JSON object"):
        await unifi_controller.connectivity.request(api_request("get", "/test"))


async def test_check_unifi_os_keeps_known_path(mock_aioresponse, unifi_controller):
    """Verify a failed check does not move requests away from UniFi OS paths."""
    unifi_controller.connectivity.is_unifi_os = True
    mock_aioresponse.get("https://host:8443", exception=client_exceptions.ClientError)
    with pytest.raises(RequestError) as exc_info:
        await unifi_controller.connectivity.check_unifi_os()
    assert type(exc_info.value) is RequestError
    assert unifi_controller.connectivity.is_unifi_os is True


@pytest.mark.parametrize(
    ("response", "match"),
    [
        (
            {"status": 400, "payload": {"code": "VALIDATION_ERROR", "message": "x"}},
            "Login received 400: x$",
        ),
        (
            {
                "status": 405,
                "body": '<html>{"username": "user", "password": "pass"}</html>',
                "content_type": "text/html",
            },
            "received 405 text/html",
        ),
        (
            {"status": 200, "body": b"null", "content_type": "application/json"},
            "not a JSON object",
        ),
    ],
)
async def test_unifios_login_error_status(
    mock_aioresponse, unifi_controller, response, match
):
    """Verify a reply without an error envelope or session fails the login."""
    unifi_controller.connectivity.is_unifi_os = True
    mock_aioresponse.post("https://host:8443/api/auth/login", **response)
    with pytest.raises(ResponseError, match=match) as exc_info:
        await unifi_controller.connectivity.login()
    assert not unifi_controller.connectivity.can_retry_login
    # An echoed request must not end up in the message
    assert "pass" not in str(exc_info.value)


@pytest.mark.parametrize(
    ("api_request", "path", "body"),
    [
        (ApiRequest, "/api/s/default", {"meta": None}),
        (ApiRequest, "/api/s/default", {"meta": {"rc": "error"}}),
        (ApiRequestV2, "/v2/api/site/default", {"errorCode": 400}),
        (ApiRequestV2, "/v2/api/site/default", {"errorCode": 400, "message": []}),
    ],
)
async def test_api_request_unexpected_envelope(
    mock_aioresponse, unifi_controller, api_request, path, body
):
    """Verify an envelope of unexpected shape raises ResponseError."""
    mock_aioresponse.get(f"https://host:8443{path}/test", payload=body)
    with pytest.raises(ResponseError, match="unexpected data"):
        await unifi_controller.connectivity.request(api_request("get", "/test"))


@pytest.mark.parametrize(
    "meta",
    [{"rc": "error"}, {"rc": "error", "msg": ["api.err.Invalid"]}],
)
async def test_login_error_without_message(mock_aioresponse, unifi_controller, meta):
    """Verify a login error envelope without a usable message still fails."""
    mock_aioresponse.post(
        "https://host:8443/api/login", status=400, payload={"meta": meta}
    )
    with pytest.raises(AiounifiException) as exc_info:
        await unifi_controller.connectivity.login()
    assert type(exc_info.value) is AiounifiException


async def test_api_request_json_charset(mock_aioresponse, unifi_controller):
    """Verify a JSON content type with parameters is decoded."""
    mock_aioresponse.get(
        "https://host:8443/api/s/default/test",
        body=b'{"meta": {"rc": "ok"}, "data": [{"a": 1}]}',
        headers={"Content-Type": "application/json; charset=UTF-8"},
    )
    assert await unifi_controller.connectivity.request(ApiRequest("get", "/test")) == {
        "meta": {"rc": "ok"},
        "data": [{"a": 1}],
    }


@pytest.mark.parametrize(
    "response",
    [
        {"status": 204},
        {"status": 200, "body": b"", "content_type": "application/octet-stream"},
    ],
)
async def test_api_request_no_content(mock_aioresponse, unifi_controller, response):
    """Verify an empty response is still an empty result."""
    mock_aioresponse.post("https://host:8443/api/s/default/test", **response)
    assert (
        await unifi_controller.connectivity.request(ApiRequest("post", "/test")) == {}
    )


@pytest.mark.parametrize(
    ("api_request", "path"),
    [
        (ApiRequest, "/api/s/default"),
        (ApiRequestV2, "/v2/api/site/default"),
    ],
)
@pytest.mark.parametrize(
    ("status", "payload", "detail"),
    [
        (
            500,
            {"error": {"code": 500, "message": "Internal Server Error"}},
            ": Internal Server Error",
        ),
        (504, {"meta": {"rc": "error", "msg": "api.err.Busy"}}, ": api.err.Busy"),
        (500, {"username": "user", "password": "pass"}, ""),
        (500, ["api.err.Busy"], ""),
        (500, {"message": None, "msg": "api.err.Busy"}, ": api.err.Busy"),
        (500, {"message": "line one\r\nline two"}, ": line one line two"),
    ],
)
async def test_api_request_server_error_json(
    mock_aioresponse, unifi_controller, api_request, path, status, payload, detail
):
    """Verify a server error keeps the error message but not the raw body."""
    mock_aioresponse.get(
        f"https://host:8443{path}/test", status=status, payload=payload
    )
    with pytest.raises(RequestError) as exc_info:
        await unifi_controller.connectivity.request(api_request("get", "/test"))
    assert str(exc_info.value).endswith(f"received {status}{detail}")


async def test_handler_update_startup_page(mock_aioresponse, unifi_controller):
    """Verify a handler update raises on the start-up page and keeps no data."""
    mock_aioresponse.get(
        "https://host:8443/api/s/default/stat/sysinfo",
        body=STARTUP_PAGE,
        content_type="text/html",
    )
    with pytest.raises(ApplicationNotReady):
        await unifi_controller.system_information.update()
    assert len(unifi_controller.system_information.items()) == 0


async def test_unifios_controller_no_csrf_token(
    mock_aioresponse, unifi_controller, unifi_called_with
):
    """Test controller communicating with a UniFi OS controller without csrf token."""
    mock_aioresponse.get(
        "https://host:8443",
        content_type="text/html",
    )
    await unifi_controller.connectivity.check_unifi_os()
    assert unifi_controller.connectivity.is_unifi_os
    assert unifi_called_with(
        "get",
        "",
        allow_redirects=False,
    )

    mock_aioresponse.post(
        "https://host:8443/api/auth/login",
        payload=LOGIN_UNIFIOS_JSON_RESPONSE,
        content_type="application/json",
    )
    await unifi_controller.connectivity.login()
    assert unifi_called_with(
        "post",
        "/api/auth/login",
        json={"username": "user", "password": "pass", "rememberMe": True},
    )


test_data = [
    ({"status": 401}, LoginRequired),
    ({"status": 403}, Forbidden),
    ({"status": 404}, EndpointNotFound),
    ({"status": 429}, ResponseError),
    ({"status": 502}, BadGateway),
    ({"status": 503}, ServiceUnavailable),
    ({"status": 500}, RequestError),
    ({"status": 504}, RequestError),
    ({"exception": client_exceptions.ClientError}, RequestError),
    (
        {"payload": {"meta": {"msg": "api.err.LoginRequired", "rc": "error"}}},
        LoginRequired,
    ),
    (
        {"payload": {"meta": {"msg": "api.err.Invalid", "rc": "error"}}},
        Unauthorized,
    ),
    (
        {"payload": {"meta": {"msg": "api.err.NoPermission", "rc": "error"}}},
        NoPermission,
    ),
    (
        {"payload": {"meta": {"msg": "api.err.Ubic2faTokenRequired", "rc": "error"}}},
        TwoFaTokenRequired,
    ),
]


@pytest.mark.parametrize(("unwanted_behavior", "expected_exception"), test_data)
async def test_controller_raise_expected_exception(
    mock_aioresponse, unifi_controller, unwanted_behavior, expected_exception
):
    """Verify request raise login required on a 401."""
    mock_aioresponse.post("https://host:8443/api/login", **unwanted_behavior)
    with pytest.raises(expected_exception):
        await unifi_controller.connectivity.login()


async def test_controller_authentication_rate_limit_error(
    mock_aioresponse, unifi_controller
):
    """Test that 429 AUTHENTICATION_FAILED_LIMIT_REACHED raises AuthenticationRateLimitError."""
    mock_aioresponse.post(
        "https://host:8443/api/login",
        status=429,
        payload={
            "message": "You've reached the login attempt limit",
            "code": "AUTHENTICATION_FAILED_LIMIT_REACHED",
        },
    )
    with pytest.raises(AuthenticationRateLimitError):
        await unifi_controller.connectivity.login()


api_request_data = [
    (
        ApiRequest,
        "/api/s/default",
        {"payload": {"meta": {"msg": "api.err.LoginRequired", "rc": "error"}}},
        LoginRequired,
    ),
    (
        ApiRequest,
        "/api/s/default",
        {"payload": {"meta": {"msg": "api.err.Invalid", "rc": "error"}}},
        Unauthorized,
    ),
    (
        ApiRequest,
        "/api/s/default",
        {"payload": {"meta": {"msg": "api.err.NoPermission", "rc": "error"}}},
        NoPermission,
    ),
    (
        ApiRequest,
        "/api/s/default",
        {"payload": {"meta": {"msg": "api.err.Ubic2faTokenRequired", "rc": "error"}}},
        TwoFaTokenRequired,
    ),
    (
        ApiRequest,
        "/api/s/default",
        {"payload": {"meta": {"msg": "api.err.OtherError", "rc": "error"}}},
        AiounifiException,
    ),
    (
        ApiRequestV2,
        "/v2/api/site/default",
        {"payload": {"errorCode": 1, "message": "api.err.LoginRequired"}},
        LoginRequired,
    ),
    (
        ApiRequestV2,
        "/v2/api/site/default",
        {"payload": {"errorCode": 2, "message": "api.err.Invalid"}},
        Unauthorized,
    ),
    (
        ApiRequestV2,
        "/v2/api/site/default",
        {"payload": {"errorCode": 3, "message": "api.err.NoPermission"}},
        NoPermission,
    ),
    (
        ApiRequestV2,
        "/v2/api/site/default",
        {"payload": {"errorCode": 4, "message": "api.err.Ubic2faTokenRequired"}},
        TwoFaTokenRequired,
    ),
    (
        ApiRequestV2,
        "/v2/api/site/default",
        {"payload": {"errorCode": 5, "message": "api.err.OtherError"}},
        AiounifiException,
    ),
]


@pytest.mark.parametrize("status", [200, 400])
@pytest.mark.parametrize(("api_request", "path", "input", "expected"), api_request_data)
async def test_api_request_error_handling(
    mock_aioresponse,
    unifi_controller: Controller,
    api_request,
    path,
    input,
    expected,
    status,
):
    """Verify a known error envelope is mapped, also with an error status."""
    mock_aioresponse.get(f"https://host:8443{path}/test", status=status, **input)
    with pytest.raises(expected) as exc_info:
        await unifi_controller.connectivity.request(api_request("get", "/test"))
    assert type(exc_info.value) is expected


async def test_api_request_relogin_on_error_status(mock_aioresponse, unifi_controller):
    """Verify a login required envelope with an error status logs in again."""
    unifi_controller.connectivity.can_retry_login = True
    url = "https://host:8443/v2/api/site/default/test"
    mock_aioresponse.get(
        url,
        status=400,
        payload={"errorCode": 401, "message": "api.err.LoginRequired"},
    )
    mock_aioresponse.post(
        "https://host:8443/api/login", payload={"meta": {"rc": "ok"}, "data": []}
    )
    mock_aioresponse.get(url, payload=[{"_id": "1"}])

    assert await unifi_controller.connectivity.request(
        ApiRequestV2("get", "/test")
    ) == {"meta": {"rc": "ok", "msg": ""}, "data": [{"_id": "1"}]}


@pytest.mark.parametrize(("unwanted_behavior", "expected_exception"), test_data)
async def test_api_request_generic_error_handling(
    mock_aioresponse,
    unifi_controller: Controller,
    unwanted_behavior,
    expected_exception,
):
    """Verify request raise login required on a 401."""
    mock_aioresponse.get("https://host:8443/api/s/default/test", **unwanted_behavior)
    with pytest.raises(expected_exception):
        await unifi_controller.connectivity.request(ApiRequest("get", "/test"))


@pytest.mark.parametrize(
    "unsupported_message", ["device:update", "unifi-device:sync", "unsupported"]
)
async def test_handle_unsupported_events(
    unifi_controller, unsupported_message, new_ws_data_fn
):
    """Test controller properly ignores unsupported events."""
    unifi_controller.ws_state_callback.reset_mock()
    new_ws_data_fn({"meta": {"message": unsupported_message}})
    unifi_controller.ws_state_callback.assert_not_called()

    assert len(unifi_controller.clients.items()) == 0


@pytest.mark.parametrize("network_api", [False, True], ids=["login", "network"])
@pytest.mark.parametrize("trusted", [False, True], ids=["untrusted", "mismatch"])
async def test_certificate_error(
    aiohttp_server, network_api: bool, trusted: bool
) -> None:
    """Both APIs distinguish verification failures from other request errors."""
    ca = trustme.CA()
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_server_cert("other.invalid" if trusted else "127.0.0.1").configure_cert(
        server_context
    )
    server = await aiohttp_server(web.Application(), ssl=server_context)
    client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if trusted:
        ca.configure_trust(client_context)

    async with ClientSession() as session:
        controller = Controller(
            Configuration(
                session,
                host=server.host,
                port=server.port,
                ssl_context=client_context,
                api_key="test",
            )
        )
        request = controller.network.get_info if network_api else controller.login
        with pytest.raises(RequestError, match="Error requesting data") as exc_info:
            await request()
        assert isinstance(
            exc_info.value.__cause__, client_exceptions.ClientConnectorCertificateError
        )
        assert isinstance(exc_info.value, CertificateError)


async def test_websocket(aiohttp_server, caplog: pytest.LogCaptureFixture) -> None:
    """Test positive websocket."""
    caplog.set_level(logging.DEBUG, logger="aiounifi")

    tls_certificate_authority = trustme.CA()
    tls_certificate = tls_certificate_authority.issue_server_cert(
        "localhost", "127.0.0.1", "::1"
    )
    ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls_certificate.configure_cert(ssl_context)

    async def handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)

        await ws.send_json({"meta": {"message": "device:update"}})
        await ws.send_json(
            {
                "meta": {"rc": "ok", "message": "dpigroup:add"},
                "data": [
                    {
                        "name": "dpi group",
                        "site_id": "5f3edd27ba4cc806a19f2d9c",
                        "_id": "61783dbdc1773a18c0c61ef6",
                    }
                ],
            }
        )
        await ws.send_bytes(b"unexpected binary message")

        await ws.send_json(
            {
                "meta": {"rc": "ok", "message": "account:sync"},
                "data": [{"name": "radius user", "x_password": "ws-secret"}],
            }
        )

        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/wss/s/default/events", handler)
    server = await aiohttp_server(app, ssl=ssl_context)

    config = Configuration(
        ClientSession(),
        server.host,
        port=server.port,
        username="user",
        password="pass",
        ssl_context=False,
    )
    controller = Controller(config)
    await controller.start_websocket()

    assert len(controller.dpi_groups.items()) == 1
    assert "radius user" in caplog.text
    assert "ws-secret" not in caplog.text


async def test_websocket_error_message(unifi_controller: Controller) -> None:
    """Raise WebsocketError when the websocket yields an error message."""
    connection = MockWebSocketConnection(
        [WSMessage(WSMsgType.ERROR, "socket failed", "")]
    )
    with (
        patch.object(
            unifi_controller.connectivity.config.session,
            "ws_connect",
            return_value=connection,
        ),
        pytest.raises(WebsocketError, match="socket failed"),
    ):
        await unifi_controller.connectivity.websocket(Mock())


async def test_websocket_closed_message(unifi_controller: Controller) -> None:
    """Stop processing when the websocket yields a closed message."""
    connection = MockWebSocketConnection(
        [WSMessage(WSMsgType.CLOSED, "connection closed", "")]
    )
    with patch.object(
        unifi_controller.connectivity.config.session,
        "ws_connect",
        return_value=connection,
    ):
        await unifi_controller.connectivity.websocket(Mock())


@pytest.mark.parametrize("error_type", ["connector", "handshake", "other"])
async def test_websocket_connection_errors(
    unifi_controller: Controller, error_type: str
) -> None:
    """Preserve expected connection errors and wrap unexpected failures."""
    if error_type == "connector":
        connection_key = ConnectionKey("host", 8443, True, None, None, None, None)
        error = client_exceptions.ClientConnectorError(
            connection_key, OSError("connection failed")
        )
        expected_exception = client_exceptions.ClientConnectorError
    elif error_type == "handshake":
        error = client_exceptions.WSServerHandshakeError(
            Mock(real_url="https://host:8443"), (), status=401, message="rejected"
        )
        expected_exception = client_exceptions.WSServerHandshakeError
    else:
        error = RuntimeError("unexpected failure")
        expected_exception = WebsocketError

    with (
        patch.object(
            unifi_controller.connectivity.config.session,
            "ws_connect",
            side_effect=error,
        ),
        pytest.raises(expected_exception) as raised,
    ):
        await unifi_controller.connectivity.websocket(Mock())

    if error_type == "other":
        assert raised.value.__cause__ is error
    else:
        assert raised.value.__notes__


def test_log_redaction_preserves_non_string_keys() -> None:
    """Leave values unchanged when a mapping key is not a string."""
    assert _redact({1: "value"}) == {1: "value"}


async def test_login_malformed_json(mock_aioresponse, unifi_controller):
    """Test login with malformed JSON response raises RequestError."""
    mock_aioresponse.post(
        "https://host:8443/api/login",
        body="not json",
        content_type="application/json",
    )
    with pytest.raises(RequestError):
        await unifi_controller.connectivity.login()


async def test_login_missing_csrf_and_cookie(mock_aioresponse, unifi_controller):
    """Test login with missing csrf and cookie headers does not break."""
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "ok"}, "data": []},
        content_type="application/json",
    )
    await unifi_controller.connectivity.login()
    # Headers should not be set
    assert "x-csrf-token" not in unifi_controller.connectivity.headers
    assert "Cookie" not in unifi_controller.connectivity.headers


async def test_login_2fa_failure(mock_aioresponse, unifi_controller):
    """Test login with repeated 2FA failure raises correct error."""
    # First response triggers 2FA
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "error", "msg": "api.err.Ubic2faTokenRequired"}},
        content_type="application/json",
    )
    # Second response is also error
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "error", "msg": "api.err.Ubic2faTokenRequired"}},
        content_type="application/json",
    )
    with pytest.raises(TwoFaTokenRequired):
        await unifi_controller.connectivity.login()


async def test_login_2fa_success_after_error(mock_aioresponse, unifi_controller):
    """Test login with correct 2FA after initial error succeeds and sets headers."""
    # Ensure totp_secret is set for 2FA retry
    unifi_controller.connectivity.config.totp_secret = TOTP_SECRET
    # First response triggers 2FA
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "error", "msg": "api.err.Ubic2faTokenRequired"}},
        content_type="application/json",
    )
    # Second response is success
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={"meta": {"rc": "ok"}, "data": []},
        content_type="application/json",
        headers={"x-csrf-token": "token", "Set-Cookie": "cookie"},
    )
    await unifi_controller.connectivity.login()
    assert unifi_controller.connectivity.headers["x-csrf-token"] == "token"
    assert unifi_controller.connectivity.headers["Cookie"] == "cookie"


async def test_login_sso_mfa_missing_totp_secret(mock_aioresponse, unifi_controller):
    """Test login with SSO MFA but missing totp_secret raises TwoFaTokenRequired."""
    unifi_controller.connectivity.config.totp_secret = None
    mock_aioresponse.post(
        "https://host:8443/api/login",
        status=499,
        payload={
            "code": "MFA_AUTH_REQUIRED",
            "message": "MFA authentication required",
            "data": {"mfaCookie": "UBIC_2FA=abc123"},
        },
        content_type="application/json",
    )
    with pytest.raises(TwoFaTokenRequired):
        await unifi_controller.connectivity.login()


async def test_debug_log_hides_secrets(
    mock_aioresponse, unifi_controller, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that secret values of requests and responses are not logged."""
    caplog.set_level(logging.DEBUG, logger="aiounifi")
    mock_aioresponse.put(
        "https://host:8443/api/s/default/rest/wlanconf/123",
        payload={
            "meta": {"rc": "ok"},
            "data": [
                {
                    "_id": "123",
                    "x_passphrase": "response-secret",
                    "x_aes": True,
                    "private_preshared_keys": [{"password": "ppsk-secret"}],
                }
            ],
        },
    )

    await unifi_controller.request(
        WlanChangePasswordRequest.create("123", "request-secret")
    )

    assert "request-secret" not in caplog.text
    assert "response-secret" not in caplog.text
    assert "ppsk-secret" not in caplog.text
    assert '"x_aes":true' in caplog.text


async def test_debug_log_hides_login_secrets(
    mock_aioresponse, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that credentials, tokens and cookies of a login are not logged."""
    caplog.set_level(logging.DEBUG, logger="aiounifi")
    mock_aioresponse.post(
        "https://host:8443/api/login",
        payload={
            "meta": {"rc": "ok"},
            "data": [
                {
                    "deviceToken": "device-secret",
                    "ssoAuth": {"name": "sso", "value": "sso-secret"},
                }
            ],
        },
        headers={"x-csrf-token": "csrf-secret", "Set-Cookie": "unifises=cookie-secret"},
    )
    async with ClientSession() as session:
        controller = Controller(
            Configuration(session, "host", username="user", password="login-secret")
        )
        controller.connectivity.is_unifi_os = False
        await controller.connectivity.login()

    assert "Logged in to UniFi" in caplog.text
    for secret in (
        "login-secret",
        "device-secret",
        "sso-secret",
        "csrf-secret",
        "cookie-secret",
    ):
        assert secret not in caplog.text
