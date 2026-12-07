# WAC Lighting for Home Assistant

A custom Home Assistant integration for WAC Lighting ColorScaping transformers.

## Current status

**0.2.0 — fixture discovery and light entities.** The integration discovers compatible transformers through Zeroconf, reads the existing fixture list and fixture details, and creates one Home Assistant light entity for each supported lighting fixture. It polls fixture state every 30 seconds and supports basic on/off, brightness, RGB, and tunable-white commands according to the reported fixture type.

This version has been committed but has not yet been validated with hassfest or tested against the physical transformer. The supplied API documentation is version 1.91 while the example transformer advertises protocol version 2.00.

## Fixture handling

| Type | WAC fixture type | Home Assistant handling |
| ---: | --- | --- |
| 0 | Single Color Dimmable Light | On/off and brightness |
| 1 | Tunable White Dimmable Light | On/off, brightness, color temperature |
| 2 | RGBW Dimmable Light | On/off, brightness, RGB; color temperature when valid limits are reported |
| 3 | Motorized Trackhead – Single Color Dimmable Light | On/off and brightness |
| 6 | ELV Single Color Dimmable Light | On/off and brightness |
| 14 | Low power decorative light | On/off, brightness, color temperature |
| 15 | High power decorative light | On/off, brightness, color temperature |

Wall stations, controllers, and fans are not exposed as lights.

Fixture addresses are used as stable entity identifiers alongside the transformer MAC address. The entity name comes from the fixture name reported by the transformer.

## API behavior

The integration uses the local HTTP service advertised by Zeroconf:

- POST /fixture with action 5 lists existing fixture addresses.
- POST /fixture with action 3 and the address array reads fixture state, type, configuration, and details.
- POST /fixture with action 4 controls an individual light.

It does not invoke action 7 (fixture search), modify fixture names, or configure fixtures.

Brightness uses the WAC 0–10000 scale and is translated to Home Assistant's 0–255 scale. RGB channels use 0–255 values. Tunable-white fixtures use the WAC seven-step colorTempLevel control, mapped across the reported Kelvin range (or a 2000–6500 K fallback when the transformer omits optional limits). RGBW fixtures use mixColorTemp in Kelvin.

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

## Development notes

The supplied WAC API document is version 1.91, while the sample transformer advertises protocol version 2.00. The transport and request/response behavior should be verified against the actual device before relying on this implementation. Tunable-white fixtures use default 2000–6500 K limits only when the API omits optional minimum and maximum color-temperature values.

## License

MIT
