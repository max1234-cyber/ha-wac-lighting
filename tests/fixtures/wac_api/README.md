# WAC API response fixtures

These JSON files are minimal, deterministic test samples for the fields the
integration currently consumes or the tests explicitly verify.

**Provenance:** samples are based on the API response shapes and fields observed
during development, but they are not byte-for-byte captures from either installed
controller. Addresses, names, and state values are anonymized replacements that
preserve their data types and semantic roles. They are not a complete vendor schema.

The fixtures intentionally omit unrelated response properties. Add a field only
when production code consumes it or a test specifically needs to exercise it.
The fixture `state.online` field is intentionally retained because the integration
uses it to report each light's Home Assistant availability. The action-4 control
response contains only `{"result": 0}`, reflecting the documented minimal success
response; the actual response from the user's controller has not yet been captured.

| File | API operation represented |
|---|---|
| `device_info.json` | `POST /device` with `{"query": true}` |
| `fixture_address_list.json` | `POST /fixture` action 5 |
| `fixture_read_batch.json` | `POST /fixture` action 3 with an address array |
| `fixture_read_single.json` | `POST /fixture` action 3 with one address |
| `fixture_control_success.json` | `POST /fixture` action 4 success response |
| `group_address_list.json` | `POST /group` action 5 |
| `group_read.json` | `POST /group` action 3 |

Tests using these fixtures live in `tests/test_api_fixtures.py`.
