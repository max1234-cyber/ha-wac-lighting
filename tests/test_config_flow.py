"""Tests for WAC controller discovery and location-aware config flow."""
from __future__ import annotations  # noqa: I001

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    CONF_MAC,
    CONF_NAME,
    DOMAIN,
)
from custom_components.wac_lighting.config_flow import (
    WACLightingConfigFlow,
    _normalise_mac,
    _normalise_properties,
)
from custom_components.wac_lighting.coordinator import WACApi


def test_normalise_properties_decodes_bytes_and_casefolds_keys():
    assert _normalise_properties({b"Protocol": b"com.waclighting.strut", " MAC ": "aa-bb"}) == {
        "protocol": "com.waclighting.strut", "mac": "aa-bb"
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("08:A6:F7:6C:2A:4C", "08:A6:F7:6C:2A:4C"),
        ("08-a6-f7-6c-2a-4c", "08:A6:F7:6C:2A:4C"),
        ("08a6.f76c.2a4c", "08:A6:F7:6C:2A:4C"),
        ("invalid", None),
        ("12345678901", None),
    ],
)
def test_normalise_mac(value, expected):
    assert _normalise_mac(value) == expected


async def test_prepare_controller_uses_location_id_and_api_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._context = {}
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "location-west",
            "staMac": "08-a6-f7-6c-2a-4c", "deviceName": "West Controller",
        }),
    ):
        assert await flow._prepare_controller("10.1.8.64", 80) is None

    assert flow._location_id == "location-west"
    assert flow._controller[CONF_MAC] == "08:A6:F7:6C:2A:4C"
    assert flow._controller[CONF_NAME] == "West Controller"


async def test_prepare_controller_requires_location_id(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "staMac": "08:A6:F7:6C:2A:4C"
        }),
    ):
        assert await flow._prepare_controller("host", 80) == "missing_location_id"


async def test_zeroconf_flow_queries_controller_and_shows_confirmation(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery", (),
        {
            "properties": {
                b"Protocol": b"com.waclighting.strut",
                b"MAC": b"08:A6:F7:6C:2A:4C",
                b"Firmware Ver": b"01.04.0196",
                b"Protocol Ver": b"2.00",
            },
            "ip_address": "10.1.8.64",
            "port": 80,
            "name": "WAC_CS_6C2A4C._easylink._tcp.local.",
        },
    )()
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "deviceName": "West Controller", "staMac": "08:A6:F7:6C:2A:4C",
        }),
    ):
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._controller[CONF_NAME] == "West Controller"
    assert flow._discovery_name == "WAC_CS_6C2A4C"
    assert flow.context["title_placeholders"]["name"] == "WAC_CS_6C2A4C"

    confirmation = await flow.async_step_confirm()
    assert confirmation["type"] is FlowResultType.FORM
    assert confirmation["description_placeholders"]["discovery_name"] == "WAC_CS_6C2A4C"
    assert confirmation["description_placeholders"]["controller_name"] == "West Controller"
    assert confirmation["description_placeholders"]["location_name"] == "loc-1"
    assert "location_context" in confirmation["description_placeholders"]


async def test_zeroconf_aborts_immediately_when_controller_is_already_added(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "host": "10.1.8.64", "port": 80,
                CONF_MAC: "08:A6:F7:6C:2A:4C", CONF_NAME: "East Controller",
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)

    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery", (),
        {
            "properties": {
                b"Protocol": b"com.waclighting.strut",
                b"MAC": b"08:A6:F7:6C:2A:4C",
            },
            "ip_address": "10.1.8.64",
            "port": 80,
            "name": "WAC_CS_6C2A4C._easylink._tcp.local.",
        },
    )()
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "deviceName": "East Controller", "staMac": "08:A6:F7:6C:2A:4C",
        }),
    ):
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_already_added"


async def test_zeroconf_rejects_wrong_protocol(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery", (),
        {"properties": {"protocol": "other"}, "ip_address": "1.2.3.4", "port": 80},
    )()
    result = await flow.async_step_zeroconf(discovery)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_confirm_creates_one_location_entry(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._location_id = "loc-1"
    flow._location_name = "Main Residence"
    flow._controller = {
        "host": "10.1.8.64", "port": 80,
        CONF_MAC: "08:A6:F7:6C:2A:4C", CONF_NAME: "West Controller",
    }
    with patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_confirm({"location_name": "Main Residence"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "WAC Lighting loc-1"
    assert result["data"][CONF_LOCATION_ID] == "loc-1"
    assert result["data"][CONF_LOCATION_NAME] == "Main Residence"
    assert len(result["data"][CONF_CONTROLLERS]) == 1


async def test_add_second_controller_to_existing_location(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="Main Residence",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "host": "10.1.8.63", "port": 80,
                CONF_MAC: "08:A6:F7:6C:2A:80", CONF_NAME: "West",
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._location_id = "loc-1"
    flow._location_name = "Main Residence"
    flow._controller = {
        "host": "10.1.8.64", "port": 80,
        CONF_MAC: "08:A6:F7:6C:2A:4C", CONF_NAME: "East",
    }
    with patch.object(hass.config_entries, "async_reload", new=AsyncMock(return_value=True)):
        result = await flow._add_controller()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_added"
    assert len(existing.data[CONF_CONTROLLERS]) == 2


async def test_manual_flow_queries_and_adds_controller(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-2",
            "staMac": "08:A6:F7:6C:2A:4C", "deviceName": "West Controller",
        }),
    ):
        with patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
            flow, "_abort_if_unique_id_configured"
        ):
            result = await flow.async_step_user({
                CONF_HOST: "10.1.8.64", CONF_PORT: 80,
            })
            assert result["type"] is FlowResultType.FORM
            assert result["step_id"] == "confirm"
            result = await flow.async_step_confirm({
                "location_name": "West Residence",
            })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "WAC Lighting loc-2"
    assert result["data"][CONF_LOCATION_ID] == "loc-2"
    assert result["data"][CONF_LOCATION_NAME] == "West Residence"



async def test_new_location_name_defaults_to_location_id(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._context = {}
    flow._location_id = "loc-new"
    flow._controller_name = "WAC_CS_6C2A4C"
    flow._controller = {
        CONF_MAC: "08:A6:F7:6C:2A:4C",
        CONF_NAME: "WAC_CS_6C2A4C",
    }
    result = await flow.async_step_confirm()
    assert result["type"] is FlowResultType.FORM
    location_name_key = next(
        key for key in result["data_schema"].schema if key.schema == "location_name"
    )
    assert location_name_key.default() == "loc-new"


async def test_existing_location_confirmation_hides_location_name(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="Main Residence",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "host": "10.1.8.63", "port": 80,
                CONF_MAC: "08:A6:F7:6C:2A:80", CONF_NAME: "West",
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    registry = dr.async_get(hass)
    registry.async_get_or_create(
        config_entry_id=existing.entry_id,
        identifiers={(DOMAIN, "location_loc-1")},
        name="Main Residence",
    )
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._context = {}
    flow._location_id = "loc-1"
    flow._controller_name = "East"
    flow._controller = {
        "host": "10.1.8.64", "port": 80,
        CONF_MAC: "08:A6:F7:6C:2A:4C", CONF_NAME: "East",
    }
    result = await flow.async_step_confirm()
    assert result["type"] is FlowResultType.FORM
    assert "location_name" not in {
        key.schema for key in result["data_schema"].schema
    }
    assert result["description_placeholders"]["location_context"] == (
        " Controller will be added to WAC location **Main Residence**."
    )


async def test_existing_location_confirmation_aborts_without_registered_device(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="Main Residence",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "host": "10.1.8.63", "port": 80,
                CONF_MAC: "08:A6:F7:6C:2A:80", CONF_NAME: "West",
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._context = {}
    flow._location_id = "loc-1"
    flow._controller_name = "East"
    result = await flow.async_step_confirm()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "location_device_not_found"


async def test_existing_location_confirmation_uses_renamed_device_name(hass):
    # A different config entry may legally have the same device identifier.
    # Its stale name must not override this location's user-assigned name.
    stale_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Old location",
        data={CONF_LOCATION_ID: "loc-old", CONF_CONTROLLERS: []},
        version=1,
    )
    stale_entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    registry.async_get_or_create(
        config_entry_id=stale_entry.entry_id,
        identifiers={(DOMAIN, "location_loc-1")},
        name="test",
    )

    existing = MockConfigEntry(
        domain=DOMAIN,
        title="Original location title",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "host": "10.1.8.63", "port": 80,
                CONF_MAC: "08:A6:F7:6C:2A:80", CONF_NAME: "West",
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=existing.entry_id,
        identifiers={(DOMAIN, "location_loc-1")},
        name="Original location title",
    )
    registry.async_update_device(device.id, name_by_user="My Renamed WAC Location")

    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._context = {}
    flow._location_id = "loc-1"
    flow._controller_name = "East"
    flow._controller = {
        "host": "10.1.8.64", "port": 80,
        CONF_MAC: "08:A6:F7:6C:2A:4C", CONF_NAME: "East",
    }

    result = await flow.async_step_confirm()

    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["location_context"] == (
        " Controller will be added to WAC location **My Renamed WAC Location**."
    )
