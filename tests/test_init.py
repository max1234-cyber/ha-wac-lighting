"""Home Assistant config-entry setup and unload tests."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACDataUpdateCoordinator


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC Garden",
        data={
            CONF_LOCATION_ID: "location-1",
            CONF_CONTROLLERS: [{
                CONF_HOST: "10.1.8.64",
                CONF_PORT: 80,
                CONF_MAC: "08:A6:F7:6C:2A:4C",
                CONF_NAME: "Garden Controller",
                CONF_FIRMWARE_VERSION: "01.04.0196",
            }],
        },
        version=1,
    )


async def test_setup_entry_creates_location_controller_and_entities(
    hass: HomeAssistant, aioclient_mock
):
    entry = _entry()
    entry.add_to_hass(hass)

    async def populate_inventory(coordinator):
        mac = "08:A6:F7:6C:2A:4C"
        coordinator.groups = {
            10: {
                "addr": 10, "name": "Front yard",
                "members": [(mac, 1)], "controllers": {mac},
            }
        }
        coordinator._fixture_keys = [(mac, 1)]
        coordinator.async_set_updated_data({
            (mac, 1): {
                "addr": 1, "name": "Path lights", "type": 0,
                "state": {"status": True, "level": 5000, "online": True},
                "controller_mac": mac,
            }
        })

    with patch.object(
        WACDataUpdateCoordinator, "async_refresh_inventory",
        new=populate_inventory,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "light.wac_garden_path_lights" in hass.states.async_entity_ids()
    assert hass.states.get("light.wac_garden_path_lights").state == "on"
    assert "light.wac_garden_front_yard" in hass.states.async_entity_ids()
    assert hass.states.get("light.wac_garden_front_yard").attributes["icon"] == "mdi:lightbulb-group"

    registry = dr.async_get(hass)
    location = registry.async_get_device(
        identifiers={(DOMAIN, "location_location-1")}
    )
    controller = registry.async_get_device(
        identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")}
    )
    assert location is not None
    assert controller is not None
    assert controller.via_device_id == location.id
    assert controller.manufacturer == "WAC Lighting"
    assert controller.model == "ColorScaping Transformer"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_setup_entry_keeps_location_when_controller_is_unavailable(
    hass: HomeAssistant, aioclient_mock
):
    entry = _entry()
    entry.add_to_hass(hass)

    async def unavailable_inventory(coordinator):
        coordinator.controller_errors["08:A6:F7:6C:2A:4C"] = "controller offline"
        coordinator.async_set_updated_data({})

    with patch.object(
        WACDataUpdateCoordinator, "async_refresh_inventory",
        new=unavailable_inventory,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.entry_id in hass.data[DOMAIN]
    registry = dr.async_get(hass)
    assert registry.async_get_device(
        identifiers={(DOMAIN, "location_location-1")}
    ) is not None
    assert registry.async_get_device(
        identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")}
    ) is not None
