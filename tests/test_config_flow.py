"""Tests for the simplified WAC location config flow."""
from __future__ import annotations

from ipaddress import ip_address
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.config_flow import (
    WACLightingConfigFlow,
    _normalise_mac,
)
from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_FIXTURE_POLL_INTERVAL,
    CONF_LOCATION_ID,
    CONF_POLL_AFTER_COMMUNICATION_FAILURE,
    CONF_POLL_DELAY,
    DEFAULT_FIXTURE_POLL_INTERVAL,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACApi


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("02:00:00:00:00:01", "02:00:00:00:00:01"),
        ("02-00-00-00-00-01", "02:00:00:00:00:01"),
        ("0200.0000.0001", "02:00:00:00:00:01"),
        ("invalid", None),
        ("12345678901", None),
        (None, None),
    ],
)
def test_normalise_mac(value, expected):
    assert _normalise_mac(value) == expected


async def _start_flow(hass, source=SOURCE_USER):
    flow = WACLightingConfigFlow()
    flow.hass = hass
    flow.context = {"source": source}
    return flow


async def test_manual_setup_creates_location_with_minimal_controller_data(hass):
    flow = await _start_flow(hass)
    with patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(return_value={
            "result": 0,
            "locationId": "loc-1",
            "staMac": "02-00-00-00-00-01",
            "deviceName": "WAC_CS_00_00_01",
            "firmwareVersion": "99.99.9999",
        }),
    ), patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_user({
            CONF_HOST: "192.0.2.10",
            CONF_PORT: 80,
        })
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "confirm"
        result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "loc-1"
    assert result["data"] == {
        CONF_LOCATION_ID: "loc-1",
        CONF_CONTROLLERS: [{
            "mac": "02:00:00:00:00:01",
            "host": "192.0.2.10",
            "port": 80,
            "device_name": "WAC_CS_00_00_01",
        }],
        CONF_POLL_AFTER_COMMUNICATION_FAILURE: False,
        CONF_POLL_DELAY: 30,
        CONF_FIXTURE_POLL_INTERVAL: DEFAULT_FIXTURE_POLL_INTERVAL,
    }


async def test_setup_form_includes_optional_recovery_settings(hass):
    flow = await _start_flow(hass)
    result = await flow.async_step_user()
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert {key.schema for key in result["data_schema"].schema} == {
        CONF_HOST, CONF_PORT,
    }


async def test_manual_setup_persists_enabled_poll_and_custom_delay(hass):
    flow = await _start_flow(hass)
    with patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1", "staMac": "02:00:00:00:00:01"
        }),
    ), patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
        flow, "_abort_if_unique_id_configured"
    ):
        result = await flow.async_step_user({
            CONF_HOST: "192.0.2.10",
            CONF_PORT: 80,
        })
        assert result["type"] is FlowResultType.FORM
        result = await flow.async_step_confirm({
            CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
            CONF_POLL_DELAY: 90,
            CONF_FIXTURE_POLL_INTERVAL: 120,
        })

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_POLL_AFTER_COMMUNICATION_FAILURE] is True
    assert result["data"][CONF_POLL_DELAY] == 90
    assert result["data"][CONF_FIXTURE_POLL_INTERVAL] == 120


async def test_setup_rejects_missing_location_id(hass):
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={"result": 0, "staMac": "02:00:00:00:00:01"}),
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 80})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "missing_location_id"


async def test_setup_requires_api_station_mac_without_fallback(hass):
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "mac": "02:00:00:00:00:01",
        }),
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 80})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_mac"


async def test_add_second_controller_to_existing_location(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02:00:00:00:00:02",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
        }),
    ), patch.object(
        hass.config_entries, "async_reload", new=AsyncMock(return_value=True)
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 80})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_added"
    assert len(existing.data[CONF_CONTROLLERS]) == 2
    assert existing.data[CONF_CONTROLLERS][1] == {
        "mac": "02:00:00:00:00:01",
        "host": "192.0.2.10",
        "port": 80,
    }


async def test_existing_controller_updates_connection(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02:00:00:00:00:01",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
        }),
    ), patch.object(
        hass.config_entries, "async_reload", new=AsyncMock(return_value=True)
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 8080})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_updated"
    assert existing.data[CONF_CONTROLLERS][0]["host"] == "192.0.2.10"
    assert existing.data[CONF_CONTROLLERS][0]["port"] == 8080


async def test_controller_cannot_be_added_to_another_location(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="WAC Lighting loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02:00:00:00:00:01",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-2",
            "staMac": "02:00:00:00:00:01",
        }),
    ), patch.object(flow, "_async_current_entries", return_value=[existing]):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 80})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_already_configured"


async def test_zeroconf_discovery_queries_once_and_uses_cached_details(hass):
    flow = await _start_flow(hass, SOURCE_ZEROCONF)
    discovery = SimpleNamespace(
        ip_address=ip_address("192.0.2.10"),
        port=80,
        name="WAC_CS_00_00_01._easylink._tcp.local.",
        properties={"MAC": "02:00:00:00:00:01"},
    )
    with patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(return_value={
            "result": 0,
            "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
            "deviceName": "WAC_CS_00_00_01",
        }),
    ) as read_device_info:
        discovered = await flow.async_step_zeroconf(discovery)
        assert discovered["type"] is FlowResultType.FORM
        assert discovered["step_id"] == "confirm"
        assert {key.schema for key in discovered["data_schema"].schema} == {
            CONF_POLL_AFTER_COMMUNICATION_FAILURE, CONF_POLL_DELAY,
            CONF_FIXTURE_POLL_INTERVAL,
        }
        assert flow.context["title_placeholders"] == {"name": "WAC_CS_00_00_01"}
        assert discovered["description_placeholders"] == {
            "name": "WAC_CS_00_00_01",
            "location": "loc-1",
        }
        read_device_info.assert_awaited_once()

        result = await flow.async_step_confirm({})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "loc-1"
        assert flow.unique_id == "loc-1"
        assert result["data"][CONF_CONTROLLERS][0]["device_name"] == "WAC_CS_00_00_01"
        assert result["data"][CONF_POLL_AFTER_COMMUNICATION_FAILURE] is False
        assert result["data"][CONF_POLL_DELAY] == 30
        assert result["data"][CONF_FIXTURE_POLL_INTERVAL] == DEFAULT_FIXTURE_POLL_INTERVAL
        read_device_info.assert_awaited_once()

async def test_zeroconf_adds_second_controller_to_existing_location(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02:00:00:00:00:02",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass, SOURCE_ZEROCONF)
    discovery = SimpleNamespace(
        ip_address=ip_address("192.0.2.10"),
        port=80,
        name="WAC_CS_00_00_01._easylink._tcp.local.",
        properties={"MAC": "02:00:00:00:00:01"},
    )
    with patch.object(flow, "async_set_unique_id", new=AsyncMock()), patch.object(
        flow, "_abort_if_unique_id_configured"
    ), patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(return_value={
            "result": 0,
            "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
            "deviceName": "WAC_CS_00_00_01",
        }),
    ) as read_device_info, patch.object(
        hass.config_entries, "async_reload", new=AsyncMock(return_value=True)
    ):
        discovered = await flow.async_step_zeroconf(discovery)
        assert discovered["step_id"] == "confirm"
        result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_added"
    assert len(existing.data[CONF_CONTROLLERS]) == 2
    assert existing.data[CONF_CONTROLLERS][1] == {
        "mac": "02:00:00:00:00:01",
        "host": "192.0.2.10",
        "port": 80,
        "device_name": "WAC_CS_00_00_01",
    }
    read_device_info.assert_awaited_once()


async def test_zeroconf_suppresses_controller_already_in_location(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02:00:00:00:00:01",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass)
    discovery = SimpleNamespace(
        ip_address=ip_address("192.0.2.10"),
        port=80,
        name="WAC_CS_00_00_01._easylink._tcp.local.",
        properties={"MAC": "02:00:00:00:00:01"},
    )
    with patch.object(
        WACApi,
        "read_device_info",
        new=AsyncMock(side_effect=AssertionError("API must not be queried")),
    ) as read_device_info:
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(existing.data[CONF_CONTROLLERS]) == 1
    read_device_info.assert_not_awaited()



async def test_zeroconf_ignored_mac_is_suppressed_before_api_call(hass):
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=SOURCE_IGNORE,
        unique_id="02:00:00:00:00:01",
        title="Ignored WAC controller",
        data={},
    )
    ignored.add_to_hass(hass)
    flow = await _start_flow(hass, SOURCE_ZEROCONF)
    discovery = SimpleNamespace(
        ip_address=ip_address("192.0.2.10"),
        port=80,
        name="WAC_CS_00_00_01._easylink._tcp.local.",
        properties={"MAC": "02-00-00-00-00-01"},
    )
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(side_effect=AssertionError("ignored discovery must not query API")),
    ) as read_device_info:
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    read_device_info.assert_not_awaited()


async def test_manual_setup_removes_matching_ignored_mac(hass):
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=SOURCE_IGNORE,
        unique_id="02:00:00:00:00:01",
        title="Ignored WAC controller",
        data={},
    )
    ignored.add_to_hass(hass)
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0,
            "locationId": "loc-1",
            "staMac": "02-00-00-00-00-01",
        }),
    ), patch.object(
        hass.config_entries, "async_reload", new=AsyncMock(return_value=True)
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 80})
        assert result["type"] is FlowResultType.FORM
        result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.async_get_entry(ignored.entry_id) is None
    assert flow.unique_id == "loc-1"


async def test_controller_mac_normalization_prevents_duplicate_record(hass):
    existing = MockConfigEntry(
        domain=DOMAIN,
        title="loc-1",
        unique_id="loc-1",
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [{
                "mac": "02-00-00-00-00-01",
                "host": "192.0.2.11",
                "port": 80,
            }],
        },
        version=1,
    )
    existing.add_to_hass(hass)
    flow = await _start_flow(hass)
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0, "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
        }),
    ), patch.object(
        hass.config_entries, "async_reload", new=AsyncMock(return_value=True)
    ):
        result = await flow.async_step_user({CONF_HOST: "192.0.2.10", CONF_PORT: 8080})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_updated"
    assert len(existing.data[CONF_CONTROLLERS]) == 1
    assert existing.data[CONF_CONTROLLERS][0]["mac"] == "02:00:00:00:00:01"


async def test_location_unique_id_race_aborts_second_location_creation(hass):
    flow = await _start_flow(hass)
    with patch.object(
        flow, "async_set_unique_id",
        new=AsyncMock(side_effect=AbortFlow("already_in_progress")),
    ) as set_unique_id:
        with pytest.raises(AbortFlow, match="already_in_progress"):
            await flow._async_add_controller(
                "loc-race",
                "02:00:00:00:00:01",
                "192.0.2.10",
                80,
                {"deviceName": "WAC_CS_00_00_01"},
            )
    set_unique_id.assert_awaited_once_with("loc-race")

async def test_unignored_controller_can_be_discovered_again(hass):
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=SOURCE_IGNORE,
        unique_id="02:00:00:00:00:01",
        title="Ignored WAC controller",
        data={},
    )
    ignored.add_to_hass(hass)
    await hass.config_entries.async_remove(ignored.entry_id)

    flow = await _start_flow(hass, SOURCE_ZEROCONF)
    discovery = SimpleNamespace(
        ip_address=ip_address("192.0.2.10"),
        port=80,
        name="WAC_CS_00_00_01._easylink._tcp.local.",
        properties={"MAC": "02:00:00:00:00:01"},
    )
    with patch.object(
        WACApi, "read_device_info",
        new=AsyncMock(return_value={
            "result": 0,
            "locationId": "loc-1",
            "staMac": "02:00:00:00:00:01",
            "deviceName": "WAC_CS_00_00_01",
        }),
    ) as read_device_info:
        result = await flow.async_step_zeroconf(discovery)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert flow.unique_id == "02:00:00:00:00:01"
    read_device_info.assert_awaited_once()



async def test_options_flow_defaults_to_current_fixture_poll_interval(hass):
    from custom_components.wac_lighting.config_flow import WACLightingOptionsFlow

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [],
            CONF_FIXTURE_POLL_INTERVAL: 90,
        },
        version=1,
    )
    entry.add_to_hass(hass)
    flow = WACLightingOptionsFlow()
    flow.hass = hass
    flow.handler = entry.entry_id

    result = await flow.async_step_init()

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    schema = result["data_schema"]
    markers = schema.schema
    interval_key = next(key for key in markers if key.schema == CONF_FIXTURE_POLL_INTERVAL)
    poll_key = next(key for key in markers if key.schema == CONF_POLL_AFTER_COMMUNICATION_FAILURE)
    delay_key = next(key for key in markers if key.schema == CONF_POLL_DELAY)
    defaults = schema({})
    assert defaults[CONF_FIXTURE_POLL_INTERVAL] == 90
    assert defaults[CONF_POLL_AFTER_COMMUNICATION_FAILURE] is False
    assert defaults[CONF_POLL_DELAY] == 30
    assert schema({
        CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
        CONF_POLL_DELAY: 90,
        CONF_FIXTURE_POLL_INTERVAL: 45,
    }) == {
        CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
        CONF_POLL_DELAY: 90,
        CONF_FIXTURE_POLL_INTERVAL: 45,
    }
    with pytest.raises(vol.Invalid):
        schema({
            CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
            CONF_POLL_DELAY: 90,
            CONF_FIXTURE_POLL_INTERVAL: 4,
        })


async def test_options_flow_saves_fixture_poll_interval(hass):
    from custom_components.wac_lighting.config_flow import WACLightingOptionsFlow

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_LOCATION_ID: "loc-1", CONF_CONTROLLERS: []},
        version=1,
    )
    entry.add_to_hass(hass)
    flow = WACLightingOptionsFlow()
    flow.hass = hass
    flow.handler = entry.entry_id

    result = await flow.async_step_init({
        CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
        CONF_POLL_DELAY: 90,
        CONF_FIXTURE_POLL_INTERVAL: 45,
    })

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
        CONF_POLL_DELAY: 90,
        CONF_FIXTURE_POLL_INTERVAL: 45,
    }
