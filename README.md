# WAC Lighting for Home Assistant

A custom Home Assistant integration for WAC Lighting ColorScaping transformers.

> **Unofficial project:** This repository is independently developed and is not affiliated with, endorsed by, sponsored by, or otherwise associated with WAC Lighting or WAC Group. WAC Lighting and related names and marks are the property of their respective owners.

## Current status

**0.4.0 — WAC lighting group support.** The integration discovers compatible transformers through Zeroconf, reads the fixture list and details during setup, and creates one Home Assistant light entity for each supported lighting fixture and imports user-created WAC lighting groups as light entities. It does not poll periodically: reloading the integration rescans the fixture inventory. Light commands update entity state from the state returned by the control response; if that response omits state, the integration reads that individual fixture as a fallback.

This version has been committed but has not yet been validated with hassfest or tested against the physical transformer. The supplied API documentation is version 1.91 while the example transformer advertises protocol version 2.00.

## Fixture handling

| Type | WAC fixture type | Home Assistant handling |
| ---: | --- | --- |
| 0 | Single Color Dimmable Light | On/off and brightness |
| 1 | Tunable White Dimmable Light | On/off, brightness, color temperature |
| 2 | RGBW Dimmable Light | On/off, brightness, RGB and color temperature (default 2700–6500 K unless fixture limits are reported) |
| 3 | Motorized Trackhead – Single Color Dimmable Light | On/off and brightness |
| 6 | ELV Single Color Dimmable Light | On/off and brightness |
| 14 | Low power decorative light | On/off, brightness, color temperature |
| 15 | High power decorative light | On/off, brightness, color temperature |

Wall stations, controllers, and fans are not exposed as lights. User-created WAC groups are also exposed as `light` entities with the `mdi:lightbulb-group` icon. Group on/off, brightness, and supported color commands are sent to the transformer as a single group command. The group exposes the union of member capabilities: CCT when any member is tunable-white or RGBW, and RGB when any member is RGBW. Mixed CCT groups send the applicable tunable-white and RGBW control fields together. Group brightness, current color mode, RGB color, and color temperature are derived from member fixture states; aggregate color values are averages of the relevant members. The built-in All-Default group (address 255) is intentionally excluded.

Fixture addresses are used as stable entity identifiers alongside the transformer MAC address. The entity name comes from the fixture name reported by the transformer.

## API behavior

The integration uses the local HTTP service advertised by Zeroconf:

- POST /fixture with action 5 lists existing fixture addresses.
- POST /fixture with action 3 and the address array reads fixture state, type, configuration, and details.
- POST /fixture with action 4 controls an individual light.
- POST /group with action 5 lists lighting groups, and action 3 reads their names and fixture membership.
- POST /group with action 4 controls a group. The integration then reads the member fixtures to refresh their individual states. The supplied API specification documents only action/result in the group-control response (unlike fixture control, whose response may include state); debug logging retains the complete actual response so the transformer's behavior can be checked during testing. The returned state is applied to the entity; if omitted, action 3 reads only that fixture.

It does not invoke action 7 (fixture search), modify fixture names, or configure fixtures. The integration performs its inventory scan during setup/reload; it does not periodically poll. Home Assistant’s integration reload therefore provides the manual rescan path when fixtures are added. For action 4, the API may return the resulting fixture state; that state is published directly. If the response omits its optional `state` field, the integration performs an action 3 read for that fixture only.

Brightness uses the WAC 0–10000 scale and is translated to Home Assistant's 0–255 scale. RGB channels use 0–255 values. Tunable-white fixtures use the WAC seven-step colorTempLevel control, mapped across the reported Kelvin range (or a 2000–6500 K fallback when the transformer omits optional limits). RGBW fixtures expose both RGB and color temperature. For color temperature, the integration sends white RGB values, mixColorTemp in Kelvin, and requestedMode=1; for RGB it sends the RGB values and requestedMode=2. The default RGBW range is 2700–6500 K unless valid fixture-specific limits are reported.

## Discovery

- Service type: _easylink._tcp.local.
- TXT property: Protocol=com.waclighting.strut
- Device identity: advertised MAC address
- Service port: taken from the Zeroconf advertisement (the supplied example advertises port 80)

## Installation

1. Copy custom_components/wac_lighting into your Home Assistant /config/custom_components/ directory.
2. Restart Home Assistant.
3. Open Settings → Devices & services.
4. Confirm the discovered WAC ColorScaping transformer.

Alternatively, install through HACS as a custom repository using this repository URL and the Integration category.

## API debug logging

The integration logs every API request payload and response body at DEBUG level. To enable it, add this to Home Assistant `configuration.yaml` and restart Home Assistant:

```yaml
logger:
  default: warning
  logs:
    custom_components.wac_lighting: debug
```

Then inspect Settings → System → Logs (or download the full log). The debug entries are prefixed with `WAC API request` and `WAC API response`. Disable this logger after collecting diagnostics; response bodies may include device and fixture details.

## Development notes

The supplied WAC API document is version 1.91, while the sample transformer advertises protocol version 2.00. The transport and request/response behavior should be verified against the actual device before relying on this implementation. Tunable-white fixtures use default 2000–6500 K limits only when the API omits optional minimum and maximum color-temperature values.

## License

MIT
