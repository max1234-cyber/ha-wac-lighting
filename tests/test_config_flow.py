"""Tests for WAC installation config flow and mDNS controller names."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.config_flow import (
    INSTALLATION_UNIQUE_ID,
    WACLightingConfigFlow,
    _device_name,
    _normalise_mac,
    _normalise_properties,
)
from custom_components.wac_lighting.const import DOMAIN
from custom_components.wac_lighting.coordinator import WACApi


def _discovery(
    name: str = "Garden East._easylink._tcp.local.",
    mac: str = "08:A6:F7:6C:2A:4C",
) -> object:
    """Build a small fake Zeroconf discovery record."""
    return type(
        "Discovery",
        (),
        {
            "properties": {
                b"Protocol": b"com.waclighting.strut",
                b"MAC": mac.encode(),
                b"Firmware Ver": b"01.04.0196",
                b"Protocol Ver": b"2.00",
            },
            "ip_address": "10.1.8.64",
            "port": 80,
            "name": name,
        },
    )()


def test_normalise_properties_decodes_bytes_and_casefolds_keys():
    assert _normalise_properties({b"Protocol": b"com.waclighting.strut", " MAC ": "aa-bb"}) == {
        "protocol": "com.waclighting.strut",
        "mac": "aa-bb",
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("08:A6:F7:6C:2A:4C", "08:A6:F7:6C:2A:4C"),
        ("08-a6-f7-6c-2a-4c", "08:A6:F7:6C:2A:4C"),
        ("08a6.f76c.2a4c", "08:A6:F7:6C:2A:4C"),
        ("invalid", None),
    ],
)
def test_normalise_mac(value, expected):
    assert _normalise_mac(value) == expected


@pytest.mark.parametrize(
    ("service_name", "expected"),
    [
        ("Garden East._easylink._tcp.local.", "Garden East"),
        ("Garden._easylink._tcp", "Garden"),
        ("Garden.local.", "Garden"),
        ("._easylink._tcp.local.", "WAC ColorScaping 2A4C"),
    ],
)
def test_device_name_uses_the_advertised_mdns_instance(service_name, expected):
    assert _device_name(service_name, "08:A6:F7:6C:2A:4C") == expected


async def test_first_zeroconf_discovery_creates_installation_with_mdns_name(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass

    with (
        patch.object(flow, "async_set_unique_id", new=AsyncMock()) as set_unique_id,
        patch.object(flow, "_abort_if_unique_id_configured") as abort_if_configured,
    ):
        result = await flow.async_step_zeroconf(_discovery())

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._discovered[CONF_NAME] == "Garden East"

    result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "WAC Lighting"
    assert result["data"] == {}
    assert result["subentries"][0]["subentry_type"] == "controller"
    assert result["subentries"][0]["title"] == "Controller 2A4C"
    assert result["subentries"][0]["data"][CONF_HOST] == "10.1.8.64"
    assert result["subentries"][0]["data"][CONF_MAC] == "08:A6:F7:6C:2A:4C"
    set_unique_id.assert_awaited_once_with(INSTALLATION_UNIQUE_ID)
    abort_if_configured.assert_called_once()


async def test_second_zeroconf_discovery_adds_named_controller_subentry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Garden East",
        unique_id=INSTALLATION_UNIQUE_ID,
        data={},
        subentries_data=[
            {
                "subentry_type": "controller",
                "title": "Garden East",
                "unique_id": "08:A6:F7:6C:2A:4C",
                "data": {CONF_HOST: "10.1.8.64", CONF_PORT: 80, CONF_MAC: "08:A6:F7:6C:2A:4C"},
            }
        ],
    )
    entry.add_to_hass(hass)
    flow = WACLightingConfigFlow()
    flow.hass = hass

    with patch.object(hass.config_entries, "async_add_subentry") as add_subentry:
        result = await flow.async_step_zeroconf(
            _discovery(
                "Garden West._easylink._tcp.local.",
                "08:A6:F7:6C:2A:50",
            )
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_added"
    add_subentry.assert_called_once()
    added = add_subentry.call_args.args[1]
    assert added.title == "Controller 2A50"
    assert added.data[CONF_HOST] == "10.1.8.64"
    assert added.data[CONF_MAC] == "08:A6:F7:6C:2A:50"


async def test_zeroconf_rejects_wrong_protocol(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery",
        (),
        {
            "properties": {"protocol": "other"},
            "ip_address": "1.2.3.4",
            "port": 80,
            "name": "unknown",
        },
    )()
    result = await flow.async_step_zeroconf(discovery)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_zeroconf_rejects_invalid_advertised_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery",
        (),
        {
            "properties": {"protocol": "com.waclighting.strut", "mac": "bad"},
            "ip_address": "1.2.3.4",
            "port": 80,
            "name": "unknown._easylink._tcp.local.",
        },
    )()
    result = await flow.async_step_zeroconf(discovery)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_mac"


async def test_manual_flow_creates_parent_with_first_controller_subentry(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi,
        "post",
        new=AsyncMock(return_value={"result": 0, "addr": [1, 2]}),
    ), patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(
            return_value={"staMac": "08:A6:F7:6C:2A:50", "deviceName": "API Controller Name"}
        ),
    ), patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_user(
            {
                CONF_HOST: "10.1.8.70",
                CONF_PORT: 80,
            }
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "WAC Lighting"
    assert result["data"] == {}
    controller = result["subentries"][0]
    assert controller["title"] == "Controller 2A50"
    assert controller["data"][CONF_HOST] == "10.1.8.70"
    assert controller["data"][CONF_MAC] == "08:A6:F7:6C:2A:50"


async def test_manual_flow_does_not_offer_an_editable_mac_field(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_user()
    assert CONF_MAC not in result["data_schema"].schema
    assert CONF_NAME not in result["data_schema"].schema


def _parent_entry(hass):
    """Add the parent installation required by a controller subentry flow."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting",
        data={},
        unique_id=INSTALLATION_UNIQUE_ID,
        subentries_data=[],
    )
    entry.add_to_hass(hass)
    return entry


async def _run_controller_subentry(hass, user_input, *, post_mock=None):
    """Run a controller subentry through Home Assistant's real flow manager."""
    entry = _parent_entry(hass)
    manager = hass.config_entries.subentries
    result = await manager.async_init(
        (entry.entry_id, "controller"),
        context={"source": "user"},
    )
    if post_mock is None:
        return await manager.async_configure(result["flow_id"], user_input)
    with post_mock:
        return await manager.async_configure(result["flow_id"], user_input)


async def test_controller_subentry_flow_adds_another_controller(hass):
    post_mock = patch.object(
        WACApi,
        "post",
        new=AsyncMock(return_value={"result": 0, "addr": [1, 2]}),
    )
    with patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(
            return_value={"staMac": "08:A6:F7:6C:2A:4D", "deviceName": "API Controller Name"}
        ),
    ):
        result = await _run_controller_subentry(
            hass,
            {
                CONF_HOST: "10.1.8.65",
                CONF_PORT: 80,
            },
            post_mock=post_mock,
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Controller 2A4D"
    assert result["data"][CONF_HOST] == "10.1.8.65"
    assert result["unique_id"] == "08:A6:F7:6C:2A:4D"


async def test_controller_subentry_flow_does_not_offer_an_editable_mac_field(hass):
    entry = _parent_entry(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "controller"), context={"source": "user"}
    )
    assert CONF_MAC not in result["data_schema"].schema
    assert CONF_NAME not in result["data_schema"].schema


async def test_controller_subentry_flow_reports_connection_error(hass):
    post_mock = patch.object(
        WACApi,
        "post",
        new=AsyncMock(side_effect=HomeAssistantError("offline")),
    )
    result = await _run_controller_subentry(
        hass,
        {CONF_HOST: "10.1.8.65", CONF_PORT: 80},
        post_mock=post_mock,
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "cannot_connect"
