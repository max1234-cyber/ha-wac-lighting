"""Home Assistant config-entry setup and unload tests."""
from __future__ import annotations

from unittest.mock import patch

from aiohttp import ClientError
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import CONF_FIRMWARE_VERSION, CONF_MAC, DOMAIN


async def test_setup_entry_creates_device_and_light(hass: HomeAssistant, aioclient_mock):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Garden",
        data={
            CONF_HOST: "10.1.8.64",
            CONF_PORT: 80,
            CONF_MAC: "08:A6:F7:6C:2A:4C",
            CONF_FIRMWARE_VERSION: "01.04.0196",
        },
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(
        "http://10.1.8.64:80/device",
        json={"result": 0, "deviceName": "WAC Garden"},
    )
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
                }
            ],
        },
    )
    aioclient_mock.post("http://10.1.8.64:80/group", json={"result": 0, "addr": [255, 10]})
    aioclient_mock.post(
        "http://10.1.8.64:80/group",
        json={"result": 0, "group": [{"addr": 10, "name": "Front yard", "fixture": [1]}]},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert "light.path_lights" in hass.states.async_entity_ids()
    assert hass.states.get("light.path_lights").state == "on"
    assert "light.front_yard" in hass.states.async_entity_ids()
    assert hass.states.get("light.front_yard").attributes["icon"] == "mdi:lightbulb-group"
    device = next(iter(dr.async_get(hass).devices.values()))
    assert device.manufacturer == "WAC Lighting"
    assert device.model == "ColorScaping Transformer"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_setup_entry_keeps_offline_controller_isolated(hass, aioclient_mock):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Offline controller",
        data={CONF_HOST: "10.1.8.64", CONF_PORT: 80, CONF_MAC: "08:A6:F7:6C:2A:4C"},
    )
    entry.add_to_hass(hass)
    aioclient_mock.post("http://10.1.8.64:80/fixture", exc=ClientError("offline"))
    aioclient_mock.post("http://10.1.8.64:80/device", exc=ClientError("offline"))

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert len(runtime.controllers) == 1
    assert not runtime.controllers[0].coordinator.last_update_success
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]
