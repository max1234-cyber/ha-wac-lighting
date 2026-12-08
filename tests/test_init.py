"""Installation setup and independent-controller tests."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import DOMAIN
from custom_components.wac_lighting.coordinator import WACApi

MAC = "08:A6:F7:6C:2A:4C"


def _entry() -> MockConfigEntry:
    """Return an installation with one controller subentry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC_CS_6C2A80",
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


@pytest.fixture
def mock_api():
    """Mock the three controller API reads performed during setup."""
    with (
        patch.object(
            WACApi,
            "list_fixtures",
            new=AsyncMock(
                return_value=[
                    {
                        "addr": 1,
                        "name": "Path lights",
                        "type": 0,
                        "state": {"status": True, "level": 5000, "online": True},
                        "detail": {"model": "WAC-Path-1", "fwVer": "1.2"},
                    }
                ]
            ),
        ),
        patch.object(
            WACApi,
            "list_groups",
            new=AsyncMock(
                return_value=[
                    {"addr": 10, "name": "Front yard", "fixture": [1]}
                ]
            ),
        ),
        patch.object(
            WACApi,
            "read_device_info",
            new=AsyncMock(
                return_value={
                    "result": 0,
                    "deviceName": "Controller internal name",
                    "staMac": MAC,
                    "systemType": "ColorScaping",
                    "scmVer": "3.0",
                    "fwVer": "01.04.0196",
                    "uptimeSeconds": 1234,
                }
            ),
        ),
    ):
        yield


async def test_setup_entry_creates_controller_fixture_and_group_entities(
    hass: HomeAssistant, mock_api
):
    entry = _entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("light.path_lights").state == "on"
    assert "light.controller_internal_name_front_yard" in hass.states.async_entity_ids()
    assert "sensor.controller_internal_name_connection" in hass.states.async_entity_ids()
    assert hass.states.get("sensor.controller_internal_name_connection").state == "Connected"

    registry = dr.async_get(hass)
    controller = next(
        (
            device
            for device in registry.devices.values()
            if (DOMAIN, MAC) in device.identifiers
        ),
        None,
    )
    assert controller is not None
    assert controller.name == "Controller internal name"  # API-reported name wins
    assert controller.manufacturer == "WAC Lighting"
    assert controller.model == "ColorScaping Transformer"

    installation_device = next(
        (
            device
            for device in registry.devices.values()
            if (DOMAIN, "installation") in device.identifiers
        ),
        None,
    )
    assert installation_device is not None
    assert installation_device.name == "WAC Lighting Installation"
    assert controller.via_device_id == installation_device.id
    assert entry.title == "WAC Lighting"
    assert entry.subentries[next(iter(entry.subentries))].title == "Controller 2A4C"

    fixture = next(
        (
            device
            for device in registry.devices.values()
            if (DOMAIN, f"{MAC}_fixture_1") in device.identifiers
        ),
        None,
    )
    assert fixture is not None
    assert fixture.name == "Path lights"
    assert fixture.via_device_id == controller.id

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_offline_controller_does_not_prevent_installation_setup(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    with (
        patch.object(
            WACApi,
            "list_fixtures",
            new=AsyncMock(side_effect=HomeAssistantError("offline")),
        ),
        patch.object(
            WACApi,
            "list_groups",
            new=AsyncMock(side_effect=HomeAssistantError("offline")),
        ),
        patch.object(
            WACApi,
            "read_device_info",
            new=AsyncMock(side_effect=HomeAssistantError("offline")),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.controller_2a4c_connection").state == "Unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_same_named_groups_merge_across_two_controllers(hass):
    entry = MockConfigEntry(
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
                    "name": "Garden East",
                },
            },
            {
                "subentry_type": "controller",
                "title": "Garden West",
                "unique_id": "08:A6:F7:6C:2A:50",
                "data": {
                    "host": "10.1.8.65",
                    "port": 80,
                    "mac": "08:A6:F7:6C:2A:50",
                    "name": "Garden West",
                },
            },
        ],
    )
    entry.add_to_hass(hass)

    east_fixture = {
        "addr": 1,
        "name": "East path lights",
        "type": 0,
        "state": {"status": True, "level": 5000, "online": True},
    }
    west_fixture = {
        "addr": 2,
        "name": "West path lights",
        "type": 0,
        "state": {"status": True, "level": 5000, "online": True},
    }
    with (
        patch.object(
            WACApi,
            "list_fixtures",
            new=AsyncMock(side_effect=[[east_fixture], [west_fixture]]),
        ),
        patch.object(
            WACApi,
            "list_groups",
            new=AsyncMock(
                side_effect=[
                    [{"addr": 10, "name": "Front yard", "fixture": [1]}],
                    [{"addr": 20, "name": " front   YARD ", "fixture": [2]}],
                ]
            ),
        ),
        patch.object(
            WACApi,
            "read_device_info",
            new=AsyncMock(return_value={"result": 0, "deviceName": "Internal name"}),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    entity_ids = hass.states.async_entity_ids()
    assert "light.all_controllers_front_yard" in entity_ids
    assert "light.internal_name_front_yard" in entity_ids
    assert "light.internal_name_front_yard_2" in entity_ids
    assert hass.states.get("light.all_controllers_front_yard").state == "on"
    merged_entry = er.async_get(hass).async_get("light.all_controllers_front_yard")
    assert merged_entry is not None
    installation_device = next(
        device for device in dr.async_get(hass).devices.values()
        if (DOMAIN, "installation") in device.identifiers
    )
    assert merged_entry.device_id == installation_device.id
    await hass.config_entries.async_unload(entry.entry_id)


async def test_merged_group_appears_when_second_controller_recovers(hass):
    """A controller returning online can complete a merged group without a reload."""
    entry = MockConfigEntry(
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
                    "name": "Garden East",
                },
            },
            {
                "subentry_type": "controller",
                "title": "Garden West",
                "unique_id": "08:A6:F7:6C:2A:50",
                "data": {
                    "host": "10.1.8.65",
                    "port": 80,
                    "mac": "08:A6:F7:6C:2A:50",
                    "name": "Garden West",
                },
            },
        ],
    )
    entry.add_to_hass(hass)
    east_fixture = {
        "addr": 1,
        "name": "East path lights",
        "type": 0,
        "state": {"status": True, "level": 5000, "online": True},
    }
    west_fixture = {
        "addr": 2,
        "name": "West path lights",
        "type": 0,
        "state": {"status": True, "level": 5000, "online": True},
    }

    with (
        patch.object(
            WACApi,
            "list_fixtures",
            new=AsyncMock(side_effect=[[east_fixture], [], [west_fixture]]),
        ),
        patch.object(
            WACApi,
            "list_groups",
            new=AsyncMock(
                side_effect=[
                    [{"addr": 10, "name": "Front yard", "fixture": [1]}],
                    [],
                    [{"addr": 20, "name": "Front Yard", "fixture": [2]}],
                ]
            ),
        ),
        patch.object(
            WACApi,
            "read_device_info",
            new=AsyncMock(return_value={"result": 0, "deviceName": "Internal name"}),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert "light.all_controllers_front_yard" not in hass.states.async_entity_ids()

        installation = hass.data[DOMAIN][entry.entry_id]
        west = installation.controllers[1]
        await west.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert "light.all_controllers_front_yard" in hass.states.async_entity_ids()
    assert hass.states.get("light.all_controllers_front_yard").state == "on"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_empty_installation_exposes_no_controllers_configured_status(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting",
        unique_id="wac-colorscaping-installation",
        data={},
        subentries_data=[],
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.wac_lighting_installation_status")
    assert state is not None
    assert state.state == "No controllers configured"

    assert await hass.config_entries.async_unload(entry.entry_id)
