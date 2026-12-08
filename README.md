# WAC Lighting for Home Assistant

An independent Home Assistant integration for WAC Lighting ColorScaping transformers.

> **Unofficial project:** This repository is independently developed and is not affiliated with, endorsed by, sponsored by, or otherwise associated with WAC Lighting or WAC Group. WAC Lighting and related names and marks are the property of their respective owners.

## Current status

**0.5.0 — multi-controller installation architecture.** One Home Assistant config entry represents a logical WAC installation. Each physical ColorScaping controller is stored as a controller subentry and receives its own API client, 60-second data coordinator, controller device, and independent availability state. A controller that is offline does not prevent other controllers in the installation from being set up or polled.

The integration is an early implementation and should be tested against the actual controllers and fixtures before relying on it for critical lighting. The supplied API documentation is version 1.91 while the example controller advertises protocol version 2.00.

## Installation and controller discovery

- The first controller discovered through `_easylink._tcp.local.` creates the installation. The mDNS service-instance name identifies the discovered controller and is used as a fallback; the Home Assistant controller device name comes from the controller's `deviceName` field returned by POST `/device` with `{"query": true}`.
- Additional compatible WAC controllers discovered on the same Home Assistant instance are added as controller subentries to the existing installation.
- The installation can also be created manually by entering the first controller's host and port. When adding or reconfiguring a controller from the UI, only its host and port are entered; its display name is fetched from the controller's API-reported `deviceName`.
- The TXT property `Protocol=com.waclighting.strut` is used to identify supported devices. MAC address, firmware version, protocol version, service host, and service port are retained where advertised.

The installation appears as a single **WAC Lighting** integration with a **WAC Lighting Installation** parent device. Controller connection subentries use short MAC-suffix labels, while each controller device name shown in the Home Assistant device registry follows the controller's API-reported `deviceName`. Fixture devices are children of their controller, and combined installation-level groups are attached to the installation device. The mDNS/subentry name remains the fallback when the API does not return a usable name; the reported name is also available as a diagnostic sensor.

## Devices and entities

### Controller devices

Each controller appears as a separate WAC ColorScaping Transformer device. It owns the fixtures and controller-local groups associated with that physical controller.

Controller diagnostic sensors include connection status, controller-reported name, station MAC, system type, SCM version, firmware version, and uptime. If the installation has no controller subentries, an installation-status sensor reports `No controllers configured`. The connection sensor reports `Connected` or `Unavailable` based on that controller's latest inventory poll.

### Fixture devices

Every discovered fixture is represented as a child device of its physical controller. Supported lighting fixtures also receive a Home Assistant light entity. Fixture diagnostic sensors expose online status and the hardware/state details returned by the controller, including model, LED driver, fixture firmware, schematic/PCB/bus versions, rated output current, configured current level, and capability flags when present.

Supported fixture types:

| Type | WAC fixture type | Home Assistant handling |
| ---: | --- | --- |
| 0 | Single Color Dimmable Light | On/off and brightness |
| 1 | Tunable White Dimmable Light | On/off, brightness, color temperature |
| 2 | RGBW Dimmable Light | On/off, brightness, RGB and color temperature |
| 3 | Motorized Trackhead – Single Color Dimmable Light | On/off and brightness |
| 6 | ELV Single Color Dimmable Light | On/off and brightness |
| 14 | Low power decorative light | On/off, brightness, color temperature |
| 15 | High power decorative light | On/off, brightness, color temperature |

Other fixture types are not exposed as lights. Their fixture inventory can still be inspected in the controller's API/debug logs.

### WAC groups

Two types of group lights are exposed:

- **Controller-local groups** retain the WAC transformer's native group command. Their names are prefixed with the controller name so that similarly named groups on different controllers remain distinguishable.
- **Installation-level groups** match group names across controllers after trimming and case-folding whitespace. A matching group becomes one combined Home Assistant light named `All controllers · [group name]` and is attached to the WAC Lighting Installation device. Commands are sent to the individual fixtures belonging to that group, routed through each fixture's own controller coordinator. Requests to a given controller are serialized to avoid overlapping operations on its shared SCM/fixture bus; different controllers can be controlled independently.

The built-in All-Default group (address 255) is excluded. The combined group exposes the union of its member capabilities. RGBW and tunable-white members can be controlled together, with group state (brightness, RGB color, or color temperature) derived from the available member fixture states.

## Polling, refresh, and availability

Each physical controller has its own 60-second polling cycle. Fixture inventory and group membership are read sequentially on a controller. Failures update only that controller's connection state and do not mark the entire installation unavailable.

Reloading the WAC Lighting integration reloads all controller coordinators. There is deliberately no separate refresh button entity. A controller resumes polling independently after setup or reload; an offline controller can come back without reloading the other controllers.

## API behavior

The integration uses the local HTTP service advertised by Zeroconf:

- POST `/device` with `{"query": true}` reads controller metadata.
- POST `/fixture` with action 5 lists fixture addresses.
- POST `/fixture` with action 3 reads fixture state, type, configuration, and details.
- POST `/fixture` with action 4 controls an individual light.
- POST `/group` with action 5 lists groups, and action 3 reads group names and fixture membership.
- POST `/group` with action 4 controls one controller-local native group. Member fixture states are read again after the group command.
- Installation-level combined groups use fixture-level action 4 commands so each member is controlled by its own controller.

The integration does not invoke fixture search, rename fixtures, or configure fixture hardware. Schedules and controller automation programs are not imported in this version.

Brightness uses the WAC 0–10000 scale and is translated to Home Assistant's 0–255 scale. RGB channels use 0–255 values. Tunable-white fixtures use WAC's seven-step `colorTempLevel` control, mapped across reported Kelvin limits (with a 2000–6500 K fallback if the controller omits the limits). RGBW fixtures expose both RGB and color temperature, using the WAC RGB channel and `mixColorTemp`/mode fields as appropriate.

The API client logs complete request payloads and responses at DEBUG level. It also translates WAC result `-6` to the diagnostic text `SCM communication error (STRUT_SCM_COMM_ERROR)`.

## Installation

For development/testing, install the `feature/parent-installation-architecture` branch by copying `custom_components/wac_lighting` into Home Assistant's `/config/custom_components/` directory, then restart Home Assistant. Do not combine it with an older copy of the integration.

After restart, add the WAC installation through Settings → Devices & services. Confirm that the parent integration has one controller subentry per physical transformer. This unreleased development version uses only the parent/subentry layout; no legacy single-controller configuration or migration path is retained. Remove any previous development config entry before adding this version.

For normal HACS installation, use the repository's released/default version once this architecture has been merged and tagged.

## API debug logging

To enable debug logs, add the following to Home Assistant's `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.wac_lighting: debug
```

Inspect Settings → System → Logs or download the full log. The entries include WAC API request/response payloads and controller-level exceptions. Disable debug logging after collecting diagnostics; responses can include device and fixture details.

## Development and known limitations

- Validate the refactor against the physical East and West controllers, especially same-named group behavior and mixed fixture capabilities.
- Per-controller coordinator polling and controller-level failure isolation are implemented; a full Home Assistant integration reload still reloads the installation as a whole.
- Fixture hardware diagnostics are limited to the fields actually returned by a given fixture/controller. Fixture and group light capabilities are refreshed in place from controller inventory updates, without changing existing Home Assistant entity IDs.
- Schedule and automation-program import, as well as controller automation buttons, are not implemented yet.
- The supplied API document is version 1.91, while the sample controller advertises protocol version 2.00. Actual request/response behavior should be verified on the installed controller firmware.

## License

MIT
