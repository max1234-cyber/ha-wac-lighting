# WAC Lighting for Home Assistant

An unofficial Home Assistant integration for WAC Lighting ColorScaping transformers.

> **Unofficial project:** This repository is independently developed and is not affiliated with, endorsed by, sponsored by, or otherwise associated with WAC Lighting or WAC Group. WAC Lighting and related names and marks are the property of their respective owners.

## Architecture

The integration models a WAC **location** as one Home Assistant logical device. A location is identified by the `locationId` returned by the controller's `POST /device` query.

Each physical controller is added manually using its IP address or hostname. The integration reads the controller's station MAC (`staMac`) and location ID from `/device`. Controllers reporting the same location ID are added under the existing location device; controllers with a different location ID create a separate location.

- One logical Home Assistant device per WAC location.
- One child Home Assistant device per physical controller.
- Fixture lights and WAC group lights belong to the location device.
- Controller connection diagnostics belong to each controller device.
- Controller names and areas are assigned per physical controller through Home Assistant's discovery confirmation flow and remain editable in the device registry.
- Controllers can be removed individually from their Home Assistant child-device page. Removing the final controller removes the location integration entry.

## Configuration

The setup form asks for only:
- Controller IP address or hostname.
- Port (defaults to 80).

The integration queries `POST /device` and derives the immutable location ID and controller MAC. Each controller's stored configuration contains its MAC identity, network connection details (`host` and `port`), and the selected Home Assistant name and area. Firmware, protocol version, and other metadata are read from the controller at runtime.

Zeroconf discovery is enabled for `_easylink._tcp.local.`. Discovery itself does not contact the advertised device. Home Assistant first presents a discovery confirmation; only after you accept does the integration query `POST /device` to verify the controller identity and location. It then presents the controller name and area form, prefilled with the device name returned by the API.

## Fixture handling

| Type | WAC fixture type | Home Assistant handling |
| ---: | --- | --- |
| 0 | Single Color Dimmable Light | On/off and brightness |
| 1 | Tunable White Dimmable Light | On/off, brightness, color temperature |
| 2 | RGBW Dimmable Light | On/off, brightness, RGB and color temperature |
| 3 | Motorized Trackhead – Single Color Dimmable Light | On/off and brightness |
| 6 | ELV Single Color Dimmable Light | On/off and brightness |
| 14 | Low power decorative light | On/off, brightness, color temperature |
| 15 | High power decorative light | On/off, brightness, color temperature |

Wall stations, controllers, and fans are not exposed as lights. User-created WAC groups are exposed as light entities with the `mdi:lightbulb-group` icon. Groups with the same WAC group address across controllers in one location are merged into one Home Assistant entity. Group commands are sent to each controller that reports that group.

Group entities expose the union of member capabilities. CCT is exposed when any member is tunable-white or RGBW; RGB is exposed when any member is RGBW. The built-in All-Default group (address 255) is excluded.

Fixture entity IDs are based on the WAC location ID, controller MAC, and fixture address, so identical fixture addresses on different controllers remain distinct.

## Polling and topology refresh

The integration reads topology during initial setup, when the integration is reloaded, and during a full reconciliation every hour:

- Fixture address inventory: `POST /fixture`, action 5.
- Fixture details: `POST /fixture`, action 3.
- Group inventory and membership: `POST /group`, actions 5 and 3.

Fixture details and initial state are read individually, using an address list containing exactly one fixture. Periodic polling also queries each known fixture individually. It does **not** repeatedly retrieve fixture inventories or group membership.

Normal fixture state polling continues every 60 seconds. Once per hour, the integration also re-queries each controller's device information, fixture inventory, fixture details and group inventory. This automatically reconciles fixtures added or removed in the WAC app, renamed groups, and changed group membership without requiring a manual reload. If a controller is temporarily unreachable, its last-known fixtures and group memberships are retained until a later successful scan.

When a controller is removed, its fixture light entities are deleted. Group lights are location-wide and are rebuilt from the remaining controllers; groups that still exist keep their entity identity and are updated with the remaining members and capabilities.

Polling and control requests are not serialized behind a shared integration lock. A control command can run while a state poll is in flight. Per-fixture command versions prevent an older poll response from overwriting a newer state returned by a control command.

## Installation

1. Copy `custom_components/wac_lighting` into `/config/custom_components/`.
2. Restart Home Assistant.
3. Open **Settings → Devices & services → Add integration → WAC Lighting**.
4. For manual setup, enter the controller's IP address or hostname (port 80 by default). Alternatively, accept a Zeroconf discovery card.
5. For Zeroconf, confirm discovery first; the integration then queries only `/device` during controller identification and asks you to choose its Home Assistant name and area. Controllers reporting the same `locationId` join the same location device.

## API debug logging

The integration logs API request payloads and response bodies at DEBUG level. To enable it, add this to Home Assistant `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.wac_lighting: debug
```

Disable debug logging after collecting diagnostics; response bodies may include device and fixture details.

## Development notes

The supplied WAC API document is version 1.91 while an example transformer advertises protocol version 2.00. The local API behavior should be verified against the actual controller firmware.

## License

MIT
