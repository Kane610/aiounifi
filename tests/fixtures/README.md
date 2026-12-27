# Console system response

`console_system.json` is a sanitized response from a UDM Pro running UniFi OS
6.0.19 and Network 11.1.61, captured on 2026-12-24. The console name, MAC,
direct-connect domain, product identifiers, image URLs and connectivity timestamp
were replaced. The response structure and remaining values are preserved.

Read-only requests were made directly to the console using the same existing
Network Integration API key, without login, cookies or the cloud connector:

| Request | With key | Without key |
| --- | --- | --- |
| `GET /proxy/network/integration/v1/info` | 200 | 401 |
| `GET /api/system` | 200 | 200 |

The Network endpoint confirms that the credential is a working Integration API
key. `/api/system` accepts requests carrying that key, but also exposes this
information anonymously on the tested console. The revised `Controller.console.get_info()`
also returned the expected MAC in a fresh session with `DummyCookieJar` (no cookies),
followed by a successful `Controller.network.get_info()` call. TLS verification
was disabled for the local console certificate during this live check; unit tests
separately check that configured TLS contexts reach the HTTP request.

These observations do not imply that `/api/system` authenticates the key or
that every model/firmware exposes it.


## Additional consoles

Read-only checks on 2026-12-24 covered eight sites. Five consoles were reachable:
one UDM Pro, two UDRs and two UDM SEs. All five returned `mac`, `name` and
`directConnectDomain`; MACs matched independent inventory and remained stable
across two reads. The same default Network site UUID appeared on all five,
so the console MAC is needed to distinguish them.

`console_system_udr.json` is a sanitized UDR response (OS 6.0.19, Network
11.1.61). `console_system_udm_se.json` is a sanitized UDM SE response (Network
11.1.65; cloud inventory reported OS 6.1.11). The same fields as in the UDM Pro
fixture were replaced. All three fixtures are exercised with both TLS settings.

The full client and direct Network API key checks passed on the UDM Pro and
one UDR. The remaining three reachable consoles had no saved direct Network
keys: their anonymous system responses were checked with the actual decoder,
and Network info/sites were read separately through Cloud Connector. This
is not a direct-key client verification for those three consoles. The other
three sites were unreachable locally and reported offline by Cloud Connector.
Certificate verification was disabled during the probe; TLS trust was not tested.

The console endpoint is outside `/proxy/network/integration/v1`. It uses its own
response validation and status handling. The shared request helper in `interfaces/connectivity.py` performs
only HTTP request mechanics for this client and Network v1; the console does not
use the legacy login, response decoding or retry behavior in that module.
