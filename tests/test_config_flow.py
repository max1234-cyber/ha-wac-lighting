"""Tests for WAC discovery and installation/controller config flows."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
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
from custom_components.wac_lighting.const import (
    CONF_FIRMWARE_VERSION,
    CONF_MAC,
    CONF_PROTOCOL,
    CONF_PROTOCOL_VERSION,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACApi


def discovery(
    name: str = "Garden._easylink._tcp.local.",
    properties: dict | None = None,
    host: str = "10.1.8.64",
    port: int = 80,
):
    """Return a simple Zeroconf service-info object."""
    return type(
        "Discovery",
        (),
        {
            "properties": properties
            if properties is not None
            else {
                b"Protocol": b"com.waclighting.strut",
                b"MAC": b"08:A6:F7:6C:2A:4C",
                b"Firmware Ver": b"01.04.0196",
                b"Protocol Ver": b"2.00",
            },
            "ip_address": host,
            "port": port,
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
        ("12345678901", None),
    ],
)
def test_normalise_mac(value, expected):
    assert _normalise_mac(value) == expected


@pytest.mark.parametrize(
    ("service_name", "expected"),
    [
        ("Garden._easylink._tcp.local.", "Garden"),
        ("Garden._easylink._tcp", "Garden"),
        ("Garden.local.", "Garden"),
        ("._easylink._tcp.local.", "WAC ColorScaping 2A4C"),
    ],
)
def test_device_name(service_name, expected):
    assert _device_name(service_name, "08:A6:F7:6C:2A:4C") == expected


async def test_first_zeroconf_flow_confirms_and_keeps_mdns_name(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(discovery())

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._discovered[CONF_NAME] == "Garden"
    assert flow._discovered[CONF_HOST] == "10.1.8.64"
    assert flow._discovered[CONF_MAC] == "08:A6:F7:6C:2A:4C"
    assert flow._discovered[CONF_PROTOCOL] == "com.waclighting.strut"
    assert flow._discovered[CONF_PROTOCOL_VERSION] == "2.00"
    assert flow._discovered[CONF_FIRMWARE_VERSION] == "01.04.0196"

    created = await flow.async_step_confirm({})
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["title"] == "Garden"
    assert created["data"] == {}
    assert created["subentries"][0]["title"] == "Garden"
    assert created["subentries"][0]["data"][CONF_NAME] == "Garden"


async def test_subsequent_zeroconf_discovery_adds_controller_subentry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Installation",
        unique_id=INSTALLATION_UNIQUE_ID,
        data={},
    )
    entry.add_to_hass(hass)
    flow = WACLightingConfigFlow()
    flow.hass = hass

    result = await flow.async_step_zeroconf(
        discovery(
            name="West._easylink._tcp.local.",
            properties={
                "protocol": "com.waclighting.strut",
                "mac": "08:A6:F7:6C:2A:4D",
                "firmware ver": "01.04.0196",
                "protocol ver": "2.00",
            },
            host="10.1.8.65",
        )
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_added"
    assert len(entry.subentries) == 1
    subentry = next(iter(entry.subentries.values()))
    assert subentry.title == "West"
    assert subentry.data[CONF_HOST] == "10.1.8.65"


async def test_zeroconf_rejects_wrong_protocol(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(
        discovery(properties={"protocol": "other"})
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_zeroconf_rejects_invalid_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(
        discovery(properties={"protocol": "com.waclighting.strut", "mac": "bad"})
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_mac"


async def test_zeroconf_allows_missing_mac_and_uses_mdns_name(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(
        discovery(
            name="WAC_Transformer._easylink._tcp.local.",
            properties={"protocol": "com.waclighting.strut"},
            host="192.0.2.25",
            port=8080,
        )
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._discovered[CONF_HOST] == "192.0.2.25"
    assert flow._discovered[CONF_PORT] == 8080
    assert flow._discovered[CONF_NAME] == "WAC_Transformer"
    assert CONF_MAC not in flow._discovered


async def test_manual_flow_creates_installation_with_first_controller(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "post", new=AsyncMock(return_value={"result": 0, "addr": [1, 2]})
    ), patch.object(flow, "async_set_unique_id") as set_unique_id, patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_user(
            {
                CONF_HOST: "10.1.8.64",
                CONF_PORT: 80,
                CONF_MAC: "08-a6-f7-6c-2a-4c",
            }
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "WAC ColorScaping 2A4C"
    assert result["data"] == {}
    assert result["subentries"][0]["data"][CONF_HOST] == "10.1.8.64"
    assert result["subentries"][0]["data"][CONF_MAC] == "08:A6:F7:6C:2A:4C"
    set_unique_id.assert_awaited_once_with(INSTALLATION_UNIQUE_ID)


async def test_manual_flow_allows_missing_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "post", new=AsyncMock(return_value={"result": 0, "addr": [1]})
    ):
        result = await flow.async_step_user(
            {CONF_HOST: "wac-transformer.local", CONF_PORT: 8080}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {}
    assert CONF_MAC not in result["subentries"][0]["data"]


async def test_manual_flow_rejects_invalid_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_user(
        {CONF_HOST: "10.1.8.64", CONF_PORT: 80, CONF_MAC: "not-a-mac"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_mac"


async def test_manual_flow_reports_connection_failure(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "post", new=AsyncMock(side_effect=HomeAssistantError("offline"))
    ):
        result = await flow.async_step_user(
            {
                CONF_HOST: "10.1.8.64",
                CONF_PORT: 80,
                CONF_MAC: "08:A6:F7:6C:2A:4C",
            }
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "cannot_connect"
