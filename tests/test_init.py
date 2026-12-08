"""Installation setup and independent-controller tests."""
from __future__ import annotations

from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import DOMAIN


MAC = "08:A6:F7:6C:2A:4C"


def _entry() -> MockConfigEntry:
    """Return an installation with one controller subentry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting",
        unique_id="wac-colorscaping-installation",
        data={},
        subentries_data=[
            {
                "subentry_type": "controller",
                "title": "Garden East",
                "unique_id": MAC,
                "data": {
                    "host": "10.1.8.64",
                    "port": 80,
                    "mac": MAC,
                    "firmware_version": "01.04.0196",
                    "name": "Garden East",
                    "protocol": "com.waclighting.strut",
                    "protocol_version": "2.00",
                },
            }
        ],
    )


def _mock_controller_api(aioclient_mock) -> None:
    """Provide a minimal healthy fixture/group/controller response set."""
    aioclient_mock.post(
        "http://10.1.8.64:80/fixture",
        json={"result": 0, "addr": [1]},
    )
    aioclient_mock.post(
        "http://10.1.8.64:80/fixture",
        json={
            "result": 0,
            "fixture": [
                {
                    "addr": 1,
                    "name": "Path lights",
                    "type": 0,
                    "state": {"status": True, "level": 5000, "online": True},
                    "detail": {"model": "WAC-Path-1", "fwVer": "1.2"},
                }
            ],
        },
    )
    aioclient_mock.post(
        "http://10.1.8.64:80/group",
        json={"result": 0, "addr": [255, 10]},
    )
    aioclient_mock.post(
        "http://10.1.8.64:80/group",
        json={"result": 0, "group": [{"addr": 10, "name": "Front yard", "fixture": [1]}]},
    )
    aioclient_mock.post(
        "http://10.1.8.64:80/device",
        json={
            "result": 0,
            "deviceName": "Controller internal name",
            "staMac": MAC,
            "systemType": "ColorScaping",
            "scmVer": "3.0",
            "fwVer": "01.04.0196",
            "uptimeSeconds": 1234,
        },
    )


async def test_setup_entry_creates_controller_fixture_and_group_entities(
    hass: HomeAssistant, aioclient_mock
):
    entry = _entry()
    entry.add_to_hass(hass)
    _mock_controller_api(aioclient_mock)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("light.path_lights").state == "on"
    assert "light.front_yard" in hass.states.async_entity_ids()
    assert "sensor.garden_east_connection" in hass.states.async_entity_ids()
    assert hass.states.get("sensor.garden_east_connection").state == "Connected"

    registry = dr.async_get(hass)
    controller = registry.async_get_device_by_identifier((DOMAIN, MAC), entry.entry_id)
    assert controller is not None
    assert controller.name == "Garden East"  # mDNS subentry title wins over API name
    assert controller.manufacturer == "WAC Lighting"
    assert controller.model == "ColorScaping Transformer"

    fixture_identifier = (DOMAIN, f"{MAC}_fixture_1")
    fixture = next(
        (device for device in registry.devices.values() if fixture_identifier in device.identifiers),
        None,
    )
    assert fixture is not None
    assert fixture.name == "Path lights"
    assert fixture.via_device_id == controller.id

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_offline_controller_does_not_prevent_installation_setup(
    hass: HomeAssistant, aioclient_mock
):
    entry = _entry()
    entry.add_to_hass(hass)
    aioclient_mock.post("http://10.1.8.64:80/fixture", exc=ClientError("offline"))
    aioclient_mock.post("http://10.1.8.64:80/group", exc=OSError("offline"))
    aioclient_mock.post("http://10.1.8.64:80/device", exc=OSError("offline"))

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.garden_east_connection").state == "Unavailable"
    assert hass.states.get("sensor.garden_east_connection").state != "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)
