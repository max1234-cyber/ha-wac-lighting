"""Tests for WAC Zeroconf discovery and config flow."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_FIRMWARE_VERSION,
    CONF_MAC,
    CONF_PROTOCOL,
    CONF_PROTOCOL_VERSION,
    DOMAIN,
)
from custom_components.wac_lighting.config_flow import (
    WACLightingConfigFlow,
    _device_name,
    _normalise_mac,
    _normalise_properties,
)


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


async def test_zeroconf_flow_shows_confirmation(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery",
        (),
        {
            "properties": {
                b"Protocol": b"com.waclighting.strut",
                b"MAC": b"08:A6:F7:6C:2A:4C",
                b"Firmware Ver": b"01.04.0196",
                b"Protocol Ver": b"2.00",
            },
            "ip_address": "10.1.8.64",
            "port": 80,
            "name": "Garden._easylink._tcp.local.",
        },
    )()
    with patch.object(flow, "async_set_unique_id") as set_unique_id, patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_zeroconf(discovery)
    set_unique_id.assert_awaited_once_with("08:A6:F7:6C:2A:4C")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._discovered == {
        CONF_HOST: "10.1.8.64",
        CONF_PORT: 80,
        CONF_NAME: "Garden",
        CONF_MAC: "08:A6:F7:6C:2A:4C",
        CONF_PROTOCOL: "com.waclighting.strut",
        CONF_PROTOCOL_VERSION: "2.00",
        CONF_FIRMWARE_VERSION: "01.04.0196",
    }


async def test_zeroconf_rejects_wrong_protocol(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(
        type("Discovery", (), {"properties": {"protocol": "other"}, "ip_address": "1.2.3.4", "port": 80, "name": "x"})()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_zeroconf_rejects_invalid_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_zeroconf(
        type("Discovery", (), {"properties": {"protocol": "com.waclighting.strut", "mac": "bad"}, "ip_address": "1.2.3.4", "port": 80, "name": "x"})()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_mac"


async def test_zeroconf_allows_missing_mac(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    discovery = type(
        "Discovery",
        (),
        {
            "properties": {"protocol": "com.waclighting.strut"},
            "ip_address": "192.0.2.25",
            "port": 8080,
            "name": "WAC_Transformer._easylink._tcp.local.",
        },
    )()
    with patch.object(flow, "async_set_unique_id") as set_unique_id, patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow._discovered[CONF_HOST] == "192.0.2.25"
    assert flow._discovered[CONF_PORT] == 8080
    assert CONF_MAC not in flow._discovered
    set_unique_id.assert_awaited_once_with(
        "zeroconf-wac_transformer._easylink._tcp.local."
    )


async def test_confirm_creates_config_entry(hass):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow._discovered = {CONF_NAME: "Garden", CONF_HOST: "10.1.8.64", CONF_PORT: 80, CONF_MAC: "08:A6:F7:6C:2A:4C"}
    result = await flow.async_step_confirm({})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garden"
    assert result["data"] == flow._discovered


async def test_manual_flow_validates_connection_and_creates_entry(hass):
    from unittest.mock import AsyncMock

    from homeassistant.const import CONF_HOST, CONF_PORT

    from custom_components.wac_lighting.coordinator import WACApi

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
    assert result["data"][CONF_HOST] == "10.1.8.64"
    assert result["data"][CONF_PORT] == 80
    assert result["data"][CONF_MAC] == "08:A6:F7:6C:2A:4C"
    set_unique_id.assert_awaited_once_with("08:A6:F7:6C:2A:4C")


async def test_manual_flow_allows_missing_mac(hass):
    from unittest.mock import AsyncMock

    from homeassistant.const import CONF_HOST, CONF_PORT

    from custom_components.wac_lighting.coordinator import WACApi

    flow = WACLightingConfigFlow()
    flow.hass = hass
    with patch.object(
        WACApi, "post", new=AsyncMock(return_value={"result": 0, "addr": [1]})
    ), patch.object(flow, "async_set_unique_id") as set_unique_id, patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_user(
            {CONF_HOST: "wac-transformer.local", CONF_PORT: 8080}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_MAC not in result["data"]
    set_unique_id.assert_awaited_once_with("manual-wac-transformer.local-8080")


async def test_manual_flow_rejects_invalid_mac(hass):
    from homeassistant.const import CONF_HOST, CONF_PORT

    flow = WACLightingConfigFlow()
    flow.hass = hass
    result = await flow.async_step_user(
        {CONF_HOST: "10.1.8.64", CONF_PORT: 80, CONF_MAC: "not-a-mac"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"][CONF_MAC] == "invalid_mac"


async def test_manual_flow_reports_connection_failure(hass):
    from unittest.mock import AsyncMock

    from homeassistant.const import CONF_HOST, CONF_PORT
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.wac_lighting.coordinator import WACApi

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
