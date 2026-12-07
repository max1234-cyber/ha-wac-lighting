# WAC Lighting for Home Assistant

A custom Home Assistant integration for discovering WAC Lighting ColorScaping transformers on the local network.

## Current status

**0.1.0 — discovery stub.** This initial version discovers compatible transformers through Zeroconf and registers each device in Home Assistant. It does not yet create entities or send commands to the transformer.

## Discovery

The integration listens for the advertised service:

- Service type: `_easylink._tcp.local.`
- TXT property: `Protocol=com.waclighting.strut`
- Device identity: the advertised `MAC` address
- HTTP service port: normally `80`

TXT property names are handled case-insensitively. Devices are identified by MAC address, so multiple transformers can be configured independently.

The discovery matcher intentionally matches the service type first; the config flow validates the protocol and MAC address before offering setup.

## Installation

1. Copy `custom_components/wac_lighting` into your Home Assistant `/config/custom_components/` directory.
2. Restart Home Assistant.
3. Open **Settings → Devices & services**.
4. Confirm the discovered WAC ColorScaping transformer.

Alternatively, install through HACS as a custom repository using this repository URL and the **Integration** category.

## Development roadmap

- [x] Zeroconf service discovery
- [x] Protocol and MAC validation
- [x] Stable per-transformer config entries
- [x] Home Assistant device registry entry
- [ ] Investigate the local HTTP API
- [ ] Add read-only status entities once the protocol is understood
- [ ] Add safe control entities after command semantics are verified

## Known discovery record

The integration was initially developed against this service advertisement:

```text
Service:       WAC_CS_6C2A4C._easylink._tcp.local.
Type:          _easylink._tcp.local.
Port:          80
MAC:           08:A6:F7:6C:2A:4C
Protocol:      com.waclighting.strut
Protocol Ver:  2.00
Firmware Ver:  01.04.0196
Address:       10.1.8.64
```

## License

MIT
