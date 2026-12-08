# WAC Lighting for Home Assistant

An unofficial Home Assistant integration for WAC Lighting ColorScaping transformers.

> **Unofficial project:** This repository is independently developed and is not affiliated with, endorsed by, sponsored by, or otherwise associated with WAC Lighting or WAC Group. WAC Lighting and related names and marks are the property of their respective owners.

## Architecture

The integration models a WAC **location** as one Home Assistant logical device. A location is identified by the `locationId` returned by the controller's `POST /device` query.

Each physical controller is added independently through the integration's **Add hub** flow and identified by its normalized MAC address. Controllers that report the same `locationId` are added under the existing location device. Controllers with a different `locationId` create a separate location.

- One logical Home Assistant device per WAC location.
- One child Home Assistant device per physical controller.
- Fixture lights and WAC group lights belong to the location device.
- Controller connection diagnostics belong to each controller device.
- Controller display names can be edited through the integration options.
- Controllers can be removed individually from their Home Assistant child-device page. Removing the final controller removes the location integration entry.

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

## Discovery and installation

- Zeroconf service: `_easylink._tcp.local.`
- TXT protocol: `com.waclighting.strut`
- Controller identity: MAC address
- Zeroconf discovery name: advertised service-instance name (for example, `WAC_CS_6C2A4C`)
- Controller display name: `deviceName` returned by the `/device` query, editable during setup
- New location display name: defaults to `locationId` and can be edited during setup
- Location identity: `locationId` returned by `POST /device`
- Default port: 80

1. Copy `custom_components/wac_lighting` into `/config/custom_components/`.
2. Restart Home Assistant.
3. Open Settings → Devices & services.
4. Add the discovered WAC controller, or use **Add hub** and enter its IP address manually.
5. Add other controllers independently. Controllers reporting the same `locationId` join the same location device.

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


## Controller diagnostics

Each controller exposes diagnostic sensors for connection status, signal strength,
firmware version, protocol version, hardware version, and model when those values
are reported. Firmware and protocol versions fall back to the values discovered
during setup when they are not present in the `/device` response. The connection
sensor also includes the complete `/device` response as attributes, and the
integration's downloadable diagnostics include the same controller metadata.
Unknown fields are retained rather than discarded so additional controller
firmware metadata remains inspectable.
