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
