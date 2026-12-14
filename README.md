# WAC Lighting for Home Assistant
<a href="https://github.com/max1234-cyber/ha-wac-lighting/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/max1234-cyber/ha-wac-lighting/validate.yml?label=validation" alt="Validation"></a>
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com)
  
An unofficial local integration for WAC Lighting ColorScaping controllers.

> **Unofficial project:** This integration is independently developed and is not affiliated with, endorsed by, sponsored by, or otherwise associated with WAC Lighting or WAC Group. WAC Lighting and related names and marks are the property of their respective owners.

## 1. Installation

### Install through HACS

1. In Home Assistant, open **HACS → Integrations**.
2. Open the three-dot menu and select **Custom repositories**.
3. Add this repository URL: `https://github.com/max1234-cyber/ha-wac-lighting`
4. Set the category to **Integration**, then select **Add**.
5. Find **WAC Lighting** in HACS and select **Download**.
6. Restart Home Assistant.
7. Go to **Settings → Devices & services → Add integration**, search for **WAC Lighting**, and add it.

After the custom repository is added, HACS manages updates for the integration.

### Add a controller

You can add a controller in either of two ways:

- **Automatic discovery:** When Home Assistant discovers a WAC controller on the local network, select its discovery card and confirm that you want to configure it.
- **Manual setup:** Choose WAC Lighting from **Add integration** and enter the controller's IP address or hostname (port 80 by default).

During setup, the integration retrieves the controller's device information. It uses `staMac` to identify the controller, `locationId` to associate controllers belonging to the same installation, and `deviceName` as the suggested Home Assistant device name. You can customize the controller's name and assign an area later in Home Assistant's device settings.

To add another controller, repeat the process. If it reports the same `locationId`, it is added to the existing location. A different `locationId` creates a separate location.

## 2. Features

### Lights

The integration creates light entities for supported WAC fixtures:

| WAC fixture type | Home Assistant controls |
| --- | --- |
| Single Color Dimmable Light | On/off, brightness |
| Tunable White Dimmable Light | On/off, brightness, color temperature |
| RGBW Dimmable Light | On/off, brightness, RGB color, color temperature |
| Motorized Trackhead – Single Color Dimmable Light | On/off, brightness |
| ELV Single Color Dimmable Light | On/off, brightness |
| Low power decorative light | On/off, brightness, color temperature |
| High power decorative light | On/off, brightness, color temperature |

Unsupported fixture types, wall stations, controllers, and fans are not exposed as light entities.

### WAC groups

- User-created WAC groups are exposed as light entities with a group icon.
- Groups with the same group address across controllers in one location are represented by one Home Assistant entity.
- Group commands are sent to each controller that reports the group.
- Group capabilities reflect the capabilities of their supported member fixtures. Color temperature is available when a member supports tunable white or RGBW; RGB is available when a member supports RGBW.
- The built-in **All-Default** group (address 255) is excluded.

### Command handling and state updates

Every fixture, group, and automation command **waits for the controller response** before Home Assistant updates the affected fixture state. The regular **Light fixture polling frequency** is configurable in seconds (5–3600), and defaults to **60 seconds**. Set it during initial setup or later from the integration's **Configure** menu. Changing it reloads the integration so the new interval takes effect. This setting controls regular fixture-state polling; the hourly inventory reconciliation and optional delayed recovery poll remain separate.

Communication errors are still logged and reflected in controller diagnostics regardless of this setting. For group and automation commands spanning multiple controllers, each controller's response is handled independently.

### Automatic updates

- The integration performs a full inventory reconciliation hourly, checking controller information, fixture inventory and details, and group inventory and membership.
- Added or removed fixtures, renamed groups, and changed group membership are reconciled automatically.
- If a controller is temporarily unreachable, its last-known fixtures and group memberships are retained until a later successful scan.
- Reloading the integration also refreshes its inventory.

### Controller diagnostics

Each controller has diagnostic sensor entities for connection status and available metadata, including firmware/protocol/hardware information, signal strength, and API request/success/error counters when reported or available. The Connection sensor also exposes the full latest `/device` response and connection details in its attributes.

## 3. Tested fixture and automation types

### Fixture types

The integration currently recognizes and supports these WAC fixture type codes:

| WAC fixture type | Type code | Home Assistant controls |
| --- | ---: | --- |
| Single Color Dimmable Light | 0 | On/off, brightness |
| Tunable White Dimmable Light | 1 | On/off, brightness, color temperature |
| RGBW Dimmable Light | 2 | On/off, brightness, RGB color, color temperature |
| Motorized Trackhead – Single Color Dimmable Light | 3 | On/off, brightness |
| ELV Single Color Dimmable Light | 6 | On/off, brightness |
| Low power decorative light | 14 | On/off, brightness, color temperature |
| High power decorative light | 15 | On/off, brightness, color temperature |

The fixture-type handling is covered by the integration's implementation and unit tests; the tests currently exercise representative fixture metadata and state handling, not every physical product model. Physical testing of every listed type has not been confirmed.

### Automation types

WAC automation types are handled as follows:

| WAC automation type | Type code | Integration behavior |
| --- | ---: | --- |
| Standard | 1 | Activates the automation and optimistically applies its configured group and fixture states. |
| Occupancy | 2 | Activates the automation; the resulting fixture states are picked up by normal fixture-state polling. |
| Daylight | 3 | Activates the automation; the resulting fixture states are picked up by normal fixture-state polling. |

Unit tests cover standard automation behavior, including fixture actions, group actions, and group/fixture precedence, as well as conditional automation handling. Conditional outcomes are not predicted or immediately polled; normal state polling reconciles them. The optional delayed read is reserved for communication failures.

## 4. Devices and entities

The integration organizes Home Assistant around the WAC installation (`locationId`):

```text
WAC location (one Home Assistant device)
│
├── Controller (child device; identified by staMac)
│   ├── Connection and diagnostic sensors
│   └── Fixture light entities
│
├── Controller (child device; identified by staMac)
│   ├── Connection and diagnostic sensors
│   └── Fixture light entities
│
└── WAC group light entities
    (shared by the location, not duplicated per controller)
```

- **Location device:** One logical device for each WAC `locationId`. It is the parent of the physical controller devices. Location-wide group lights are associated with this device.
- **Controller devices:** One child device for each physical controller, identified by its `staMac`. The controller's suggested name is taken from its device information. You can customize its name and assign an area later in Home Assistant's device settings. Its diagnostic sensors are attached to this device.
- **Fixture lights:** Each supported fixture is associated with the controller it belongs to. Entity identity includes the location, controller MAC, and fixture address, so the same fixture address on two controllers does not collide.
- **Group lights:** A WAC group is represented once per location, even if multiple controllers report that group. Its entity is associated with the location device.

You can remove an individual controller from its child-device page. Its fixture entities are removed with it; location-wide groups are recalculated from the remaining controllers. Removing the last controller removes the location's integration entry.

## License

Apache License 2.0. See [LICENSE](LICENSE) for the full license text.
