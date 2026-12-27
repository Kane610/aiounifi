# aiounifi
Asynchronous library to communicate with Unifi Controller

## Network API v1, with an API key

`Controller.network` is a client of the official UniFi Network Integration
API, the versioned API under `/proxy/network/integration/v1` on the console.
It authenticates with an API key made in the console under
*Network → Integrations*, and needs no user, password or login. On consoles
joined to a UniFi fabric that is the only option, as those cannot hold local
users. The legacy interfaces (`controller.clients`, `controller.devices`, ...)
are unchanged and still need a local user.

```python
config = Configuration(session, "10.0.0.1", port=443, api_key="...")
network = Controller(config).network

info = await network.get_info()  # {"applicationVersion": "10.6.106"}
await network.assign_site("default")  # short name, display name or UUID

await network.devices.update()  # every page, cached by MAC address
switch = network.devices["70:a7:41:65:c0:ce"]
switch = await network.devices.get_details(switch.device_id)  # adds ports and radios
stats = await network.devices.get_statistics(switch.device_id)
await network.devices.power_cycle_port(switch.device_id, port_idx=3)
await network.devices.restart(switch.device_id)

await network.clients.update()
client = await network.clients.get_by_mac("aa:bb:cc:dd:ee:ff")
await network.clients.authorize_guest_access(client.client_id, time_limit_minutes=60)
await network.clients.unauthorize_guest_access(client.client_id)
```

The v1 API has no websocket. `update()` fetches every page of a list and then
removes cached items the console no longer returns, signalling `DELETED`.
Clients are the exception: the console lists connected clients only, so one
that leaves stays cached, as in the legacy API, and signals `CHANGED`.
`network.clients.is_connected(mac)` and `network.clients.last_seen(mac)` tell
whether and when it was last listed.
Errors are `NetworkApiError` subclasses that also inherit the legacy types
(`Unauthorized`, `Forbidden`, ...) and carry the API's structured error fields.
A `502` from a console that cannot keep up is retried twice with a short
backoff before `BadGateway` is raised.

Try it from the command line:

```sh
aiounifi 10.0.0.1 -p 443 -k <api-key>
```

## UniFi OS console information

`Controller.console` provides `get_info()` for the console's `/api/system`
endpoint, independently of Network site selection. This is a UniFi OS web API,
not an endpoint of the official Network Integration API. The latter serves
[`/v1/info`](https://developer.ui.com/network/v10.5.67/getinfo) below
`/proxy/network/integration` and returns `applicationVersion`, not console identity.
Console models and interfaces therefore live outside `network/v1`.

Configure the same
`Configuration.api_key` used by `Controller.network`; no username, password,
login or cloud connection is needed.

```python
import ssl

from aiohttp import ClientSession

from aiounifi.controller import Controller
from aiounifi.models.configuration import Configuration

async with ClientSession() as session:
    config = Configuration(
        session,
        "console.example.com",
        port=443,
        api_key="...",
        ssl_context=ssl.create_default_context(),
    )
    info = await Controller(config).console.get_info()
    console_mac = info["mac"]
    console_name = info.get("name")
```

The returned object requires a nonempty `mac`. `name` and `directConnectDomain`
are optional strings; additional console fields are retained. The client sends
`X-API-KEY` and honors the configured TLS context. Supply a context that trusts
your console's certificate.

Verified on a UDM Pro and UDR with UniFi OS 6.0.19 / Network 11.1.61 using
working Network Integration API keys. Additional UDR and UDM SE consoles
returned the same required identity fields in anonymous reads. All five
reachable consoles exposed `/api/system` without credentials: its success
does **not** validate the key.
The client requires an explicit API key for consistency with its intended use.
This console endpoint is separate from the documented Network Integration API;
other models, firmware versions and standalone Network servers may not expose it.
The sanitized response and verification details are in
[`tests/fixtures/README.md`](tests/fixtures/README.md).

HTTP 401, 403 and 404 raise `Unauthorized`, `Forbidden` and `EndpointNotFound`,
respectively. HTTP 502 and 503 raise `BadGateway` and `ServiceUnavailable`.
Other non-200 statuses (including 429), invalid JSON and malformed identity data
raise `ResponseError`. Connection failures raise `RequestError`, and certificate
verification failures raise its `CertificateError` subclass. Console calls make
one request without automatic retries and do not raise Network v1-specific errors.

## Two-factor authentication

When using `Configuration.totp_secret`, pyotp 2.12.2 and later require a
Base32 secret of at least 112 bits after decoding. Previously accepted shorter
secrets will fail during 2FA login; reconfigure 2FA on the controller to obtain
a compliant secret.

## Publishing

Repository maintenance commands:

```sh
./script/setup.sh
./script/bump_dependencies.sh       # Update direct dependencies locally
./script/bump_dependencies.sh --pr  # Validate and publish dependency updates
./script/bump_version.sh           # Update dependencies and open a release PR
./script/check.sh                   # Run CI checks in an isolated environment
uv run --locked python script/check_install.py  # Check the built wheel and CLI
```

Setup installs `uv` for the current user if needed, upgrades the Python 3.13
installation in this checkout's `.uv-python` directory to the latest patch
available to that version of `uv`, syncs `.venv` from `uv.lock`, and installs
the configured prek hooks. It preserves extra packages in an existing
compatible `.venv` and refuses to replace an environment using another
interpreter. The hooks use the locked environment for Ruff, mypy, and advisory
`ty` checks; rerun setup after dependency changes to refresh `.venv`.
CI also reports `ty` diagnostics as an advisory check. The installed-package
check builds a wheel in a temporary copy and tests it in a separate environment.

Dependency updates select stable direct releases compatible with the minimum
supported Python. Review the resulting changes, especially major-version
upgrades. The dependency updater also refreshes `uv.lock`.

Publishing from an up-to-date default branch creates a new branch and PR.
Dependency publication can also update the current branch's existing open,
same-repository PR targeting the default branch. The branch must include both
the latest default branch and its remote counterpart. Only `pyproject.toml`
and `uv.lock` may have uncommitted changes, and partially staged edits must be
resolved first.

Version bumps require a clean, up-to-date default branch and increment its
integer version; pass a higher integer to select a version explicitly, for
example `./script/bump_version.sh 105`. Publication runs isolated checks and
reports their results in the PR, but failed checks do not prevent publication.
If validation fails, project check hooks are skipped for the maintenance
commit; other Git hooks and publication safeguards still apply.
`./script/check.sh` remains strict and fails if a check fails. Publication
requires Python 3.13 or newer, `uv`, Git, and an authenticated GitHub CLI,
with `origin` pointing to the GitHub repository. If a required step fails,
completed changes remain in place for inspection. Creating a PR does not
publish a release or upload to PyPI.

The GitHub release workflow publishes to PyPI using Trusted Publishing and
generates PEP 740 publish attestations for each distribution.

Before the first release with this workflow:

1. In GitHub, create the `pypi` environment under repository settings and
   configure any desired deployment protection rules, such as required
   reviewers or allowed release tags.
2. In [PyPI's project settings](https://pypi.org/manage/project/aiounifi/settings/publishing/),
   add a GitHub Actions trusted publisher with owner `Kane610`, repository
   `aiounifi`, workflow `pythonpublish.yml`, and environment `pypi`.
3. Merge this workflow before publishing a GitHub release. After the first
   successful trusted release, verify the attestations on PyPI's release
   file details, then revoke the old PyPI API token and remove the
   `PYPI_TOKEN` GitHub secret if no other workflow uses it.

See [PyPI's attestation documentation](https://docs.pypi.org/attestations/)
for details. These are publish attestations, not build provenance.

## Acknowledgements
* Paulus Schoutsen (balloob) creator of aiohue which most of this code repository is modeled after.