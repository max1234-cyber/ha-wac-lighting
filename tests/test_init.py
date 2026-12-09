"""Home Assistant config-entry setup and unload tests."""
from __future__ import annotations  # noqa: I001

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    DOMAIN,
)
from custom_components.wac_lighting import async_remove_config_entry_device
from custom_components.wac_lighting.coordinator import WACDataUpdateCoordinator


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting",
        data={
            CONF_LOCATION_ID: "location-1",
            CONF_LOCATION_NAME: "WAC Garden",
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
    registry = dr.async_get(hass)
    stale_location = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "location_location-1")},
        name="Old WAC Name",
    )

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

    assert "light.garden_controller_path_lights" in hass.states.async_entity_ids()
    assert hass.states.get("light.garden_controller_path_lights").state == "on"
    assert "light.wac_garden_front_yard" in hass.states.async_entity_ids()
    assert (
        hass.states.get("light.wac_garden_front_yard").attributes["icon"]
        == "mdi:lightbulb-group"
    )

    registry = dr.async_get(hass)
    location = registry.async_get_device(
        identifiers={(DOMAIN, "location_location-1")}
    )
    controller = registry.async_get_device(
        identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")}
    )
    assert location is not None
    assert location.id == stale_location.id
    assert location.name == "WAC Garden"
    assert entry.title == "WAC Lighting location-1"
    assert controller is not None

    entity_registry = er.async_get(hass)
    fixture_registry_entry = entity_registry.async_get("light.garden_controller_path_lights")
    group_registry_entry = entity_registry.async_get("light.wac_garden_front_yard")
    assert fixture_registry_entry is not None
    assert fixture_registry_entry.device_id == controller.id
    assert group_registry_entry is not None
    assert group_registry_entry.device_id == location.id

    if hasattr(registry, "async_get_or_create_child"):
        assert getattr(location, "parent_device_id", None) is None
        assert controller.parent_device_id == location.id
        assert getattr(controller, "via_device_id", None) is None
        assert controller.manufacturer is None
        assert controller.model is None
    else:
        assert controller.via_device_id == location.id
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



async def test_remove_controller_keeps_location_and_reloads_remaining_controllers(hass):
    entry = _entry()
    second_mac = "08:A6:F7:6C:2A:4D"
    entry.data[CONF_CONTROLLERS].append({
        CONF_HOST: "10.1.8.65",
        CONF_PORT: 80,
        CONF_MAC: second_mac,
        CONF_NAME: "Pool Controller",
        CONF_FIRMWARE_VERSION: "01.04.0196",
    })
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    location = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "location_location-1")},
        name="WAC Garden",
    )
    if hasattr(registry, "async_get_or_create_child"):
        controller = registry.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            parent_device_id=location.id,
            identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")},
            name="Garden Controller",
        )
        registry.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            parent_device_id=location.id,
            identifiers={(DOMAIN, f"controller_{second_mac}")},
            name="Pool Controller",
        )
    else:
        controller = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")},
            via_device=(DOMAIN, "location_location-1"),
            name="Garden Controller",
        )
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"controller_{second_mac}")},
            via_device=(DOMAIN, "location_location-1"),
            name="Pool Controller",
        )

    entity_registry = er.async_get(hass)
    fixture_entity = entity_registry.async_get_or_create(
        "light", DOMAIN, "location-1_08:A6:F7:6C:2A:4C_1",
        config_entry=entry, device_id=controller.id,
    )
    remaining_controller = registry.async_get_device(
        identifiers={(DOMAIN, f"controller_{second_mac}")}
    )
    assert remaining_controller is not None
    remaining_fixture_entity = entity_registry.async_get_or_create(
        "light", DOMAIN, f"location-1_{second_mac}_1",
        config_entry=entry, device_id=remaining_controller.id,
    )
    removed_only_group = entity_registry.async_get_or_create(
        "light", DOMAIN, "location-1_group_10",
        config_entry=entry, device_id=location.id,
    )
    shared_group = entity_registry.async_get_or_create(
        "light", DOMAIN, "location-1_group_11",
        config_entry=entry, device_id=location.id,
    )
    from types import SimpleNamespace
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = SimpleNamespace(
        groups={
            10: {"controllers": { "08:A6:F7:6C:2A:4C" }},
            11: {"controllers": { "08:A6:F7:6C:2A:4C", second_mac }},
        }
    )

    with patch.object(hass.config_entries, "async_reload", return_value=True) as reload:
        assert await async_remove_config_entry_device(hass, entry, controller)

    assert entity_registry.async_get(fixture_entity.entity_id) is None
    assert entity_registry.async_get(removed_only_group.entity_id) is not None
    assert entity_registry.async_get(remaining_fixture_entity.entity_id) is not None
    assert entity_registry.async_get(shared_group.entity_id) is not None
    assert [item[CONF_MAC] for item in entry.data[CONF_CONTROLLERS]] == [second_mac]
    reload.assert_awaited_once_with(entry.entry_id)
    assert registry.async_get_device(
        identifiers={(DOMAIN, "location_location-1")}
    ) is not None
    assert location.id == registry.async_get_device(
        identifiers={(DOMAIN, "location_location-1")}
    ).id


async def test_remove_last_controller_removes_location_config_entry(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    location = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "location_location-1")},
        name="WAC Garden",
    )
    if hasattr(registry, "async_get_or_create_child"):
        controller = registry.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            parent_device_id=location.id,
            identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")},
            name="Garden Controller",
        )
    else:
        controller = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "controller_08:A6:F7:6C:2A:4C")},
            via_device=(DOMAIN, "location_location-1"),
            name="Garden Controller",
        )

    with patch.object(hass.config_entries, "async_remove") as remove:
        assert await async_remove_config_entry_device(hass, entry, controller)

    remove.assert_awaited_once_with(entry.entry_id)


async def test_remove_location_removes_entire_config_entry_and_all_controllers(hass):
    entry = _entry()
    entry.data[CONF_CONTROLLERS].append({
        CONF_HOST: "10.1.8.65",
        CONF_PORT: 80,
        CONF_MAC: "08:A6:F7:6C:2A:4D",
        CONF_NAME: "Pool Controller",
        CONF_FIRMWARE_VERSION: "01.04.0196",
    })
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    location = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "location_location-1")},
        name="WAC Garden",
    )

    with patch.object(hass.config_entries, "async_remove") as remove:
        assert await async_remove_config_entry_device(hass, entry, location)

    remove.assert_awaited_once_with(entry.entry_id)
