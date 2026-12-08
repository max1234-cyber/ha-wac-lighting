# WAC API response fixtures

These JSON files are deterministic test samples used to exercise the integration's
REST client without a physical transformer.

**Important provenance note:** these are sanitized, representative payloads based on
the API shapes and fixture-state fields observed during development. They are not
byte-for-byte captures of either installed controller. The sample fixture addresses,
names, and controller address are intentionally synthetic. Do not treat them as a
complete vendor schema.

The action-4 control response fixture contains only `{"result": 0}`, matching the
documented minimal success response. The actual action-4 response from the user's
controller has not yet been captured; once available, it should be added as a separate
hardware-capture fixture rather than silently replacing this documented sample.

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
