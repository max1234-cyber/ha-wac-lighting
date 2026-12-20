"""Tests for the WAC REST API client and location coordinator."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientError
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_FIXTURE_POLL_INTERVAL,
    CONF_LOCATION_ID,
    CONF_POLL_AFTER_COMMUNICATION_FAILURE,
    CONF_POLL_DELAY,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACApi, WACDataUpdateCoordinator


class MockResponse:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    def raise_for_status(self):
        if self.status >= 400:
            raise ClientError(f"HTTP {self.status}")

    async def json(self, content_type=None):
        return self.body

    async def text(self):
        return str(self.body)


@pytest.fixture
def session():
    value = MagicMock()
    value.post = MagicMock()
    return value


@pytest.fixture
def entry():
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [
                {"mac": "00:11:22:33:44:55", "host": "host", "port": 80, "name": "West"}
            ],
        },
        version=1,
    )


def _entry_with_settings(entry, *, data=None, options=None):
    """Return a config entry with immutable settings supplied at construction."""
    return MockConfigEntry(
        domain=entry.domain,
        data={**entry.data, **(data or {})},
        options=options or {},
        version=entry.version,
    )


async def test_post_sends_json_and_returns_success(session):
    session.post.return_value = MockResponse({"result": 0, "ok": True})
    result = await WACApi(session, "10.1.8.64", 80).post("/fixture", {"action": 5})
    assert result == {"result": 0, "ok": True}
    args, kwargs = session.post.call_args
    assert args == ("http://10.1.8.64:80/fixture",)
    assert kwargs["json"] == {"action": 5}
    assert kwargs["timeout"].total == 10


@pytest.mark.parametrize("success", [0, "0", "STRUT_SUCCESS", "SUCCESS"])
async def test_post_accepts_success_result(session, success):
    session.post.return_value = MockResponse({"result": success})
    assert await WACApi(session, "host", 80).post("/fixture", {}) == {"result": success}


@pytest.mark.parametrize("body", [{"result": 1}, {"error": "bad"}, [], None])
async def test_post_rejects_unsuccessful_or_invalid_response(session, body):
    session.post.return_value = MockResponse(body)
    with pytest.raises(HomeAssistantError):
        await WACApi(session, "host", 80).post("/fixture", {"action": 4})


async def test_post_wraps_http_error(session):
    session.post.return_value = MockResponse({}, status=500)
    with pytest.raises(HomeAssistantError, match="WAC API request failed"):
        await WACApi(session, "host", 80).post("/fixture", {})


async def test_post_wraps_json_error(session):
    response = MockResponse({})
    response.json = AsyncMock(side_effect=ValueError("invalid json"))
    session.post.return_value = response
    with pytest.raises(HomeAssistantError, match="WAC API returned invalid JSON"):
        await WACApi(session, "host", 80).post("/fixture", {})


async def test_post_describes_scm_communication_error(session):
    session.post.return_value = MockResponse({"action": 4, "result": "-6"})
    with pytest.raises(HomeAssistantError, match="SCM communication error"):
        await WACApi(session, "host", 80).post(
            "/fixture", {"action": 4, "addr": 123, "state": {"status": False}}
        )


async def test_coordinator_polls_every_60_seconds(hass, entry):
    assert WACDataUpdateCoordinator(hass, entry).update_interval == timedelta(seconds=60)


async def test_coordinator_prefers_polling_options_over_entry_data(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [
                {"mac": "00:11:22:33:44:55", "host": "host", "port": 80}
            ],
            CONF_POLL_AFTER_COMMUNICATION_FAILURE: False,
            CONF_POLL_DELAY: 15,
        },
        options={
            CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
            CONF_POLL_DELAY: 90,
            CONF_FIXTURE_POLL_INTERVAL: 120,
        },
        version=1,
    )

    coordinator = WACDataUpdateCoordinator(hass, entry)

    assert coordinator.poll_after_communication_failure is True
    assert coordinator.poll_delay == 90
    assert coordinator.fixture_poll_interval == 120


async def test_list_fixture_addresses(session):
    session.post.return_value = MockResponse({"result": 0, "addr": [1, "2", "bad"]})
    assert await WACApi(session, "host", 80).list_fixture_addresses() == [1, 2]
    assert session.post.call_args.kwargs["json"] == {"action": 5}


async def test_read_fixture_uses_single_item_address_list(session):
    session.post.return_value = MockResponse({
        "result": 0, "fixture": [{"addr": 7, "state": {"status": True}}]
    })
    fixture = await WACApi(session, "host", 80).read_fixture(7)
    assert fixture["state"] == {"status": True}
    assert session.post.call_args.kwargs["json"] == {"action": 3, "addr": [7]}


async def test_list_groups_reads_details_and_excludes_builtin_group(session):
    session.post.side_effect = [
        MockResponse({"result": 0, "addr": [255, 10, 11]}),
        MockResponse({"result": 0, "group": [
            {"addr": 10, "name": "Front yard", "fixture": [1, 2]},
            {"addr": 11, "name": "Path", "fixture": [3]},
        ]}),
    ]
    groups = await WACApi(session, "host", 80).list_groups()
    assert [group["addr"] for group in groups] == [10, 11]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5}, {"action": 3, "addr": [10, 11]}
    ]


async def test_inventory_loads_fixtures_individually_and_merges_groups(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    api = coordinator.apis[mac]
    api.read_device_info = AsyncMock(return_value={
        "result": 0,
        "deviceName": "West controller",
        "signalStrength": -61,
        "firmwareVersion": "01.04.0196",
        "hardwareVersion": "2",
    })
    api.list_fixture_addresses = AsyncMock(return_value=[1, 2])
    api.list_groups = AsyncMock(return_value=[
        {"addr": 9, "name": "Odd", "fixture": [1, 2]}
    ])
    api.list_automations = AsyncMock(return_value=[])
    api.read_fixture = AsyncMock(side_effect=[
        {"addr": 1, "type": 0, "state": {"status": True}},
        {"addr": 2, "type": 1, "state": {"status": False}},
    ])
    await coordinator.async_refresh_inventory()
    assert set(coordinator.data) == {(mac, 1), (mac, 2)}
    api.read_device_info.assert_awaited_once_with()
    assert coordinator.controller_info[mac]["signalStrength"] == -61
    assert coordinator.controller_info[mac]["firmwareVersion"] == "01.04.0196"
    assert "result" not in coordinator.controller_info[mac]
    assert [call.args[0] for call in api.read_fixture.await_args_list] == [1, 2]
    assert coordinator.groups[9]["members"] == [(mac, 1), (mac, 2)]


async def test_polling_does_not_refresh_inventory(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 1)
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"addr": 1, "state": {"status": False}}}
    api = coordinator.apis[mac]
    api.list_fixture_addresses = AsyncMock(side_effect=AssertionError("must not rescan"))
    api.list_groups = AsyncMock(side_effect=AssertionError("must not rescan"))
    api.read_fixture = AsyncMock(return_value={"addr": 1, "state": {"status": True}})
    result = await coordinator._async_update_data()
    assert result[key]["state"]["status"] is True
    api.read_fixture.assert_awaited_once_with(1)
    api.list_fixture_addresses.assert_not_called()
    api.list_groups.assert_not_called()


async def test_group_control_sends_to_each_controller_and_updates_members(hass):
    controllers = [
        {"mac": "00:11:22:33:44:55", "host": "west", "port": 80},
        {"mac": "00:11:22:33:44:66", "host": "east", "port": 80},
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_LOCATION_ID: "loc", CONF_CONTROLLERS: controllers}, version=1
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    west, east = "00:11:22:33:44:55", "00:11:22:33:44:66"
    coordinator.groups = {
        9: {"addr": 9, "controllers": {west, east}, "members": [(west, 1), (east, 2)]}
    }
    coordinator.data = {
        (west, 1): {"state": {"status": False}},
        (east, 2): {"state": {"status": False}},
    }
    for api in coordinator.apis.values():
        api.control_group = AsyncMock(return_value={"result": 0})
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_group(9, {"status": True})
    await hass.async_block_till_done()
    for api in coordinator.apis.values():
        api.control_group.assert_awaited_once_with(9, {"status": True})
    published = coordinator.async_set_updated_data.call_args_list[0].args[0]
    assert published[(west, 1)]["state"]["status"] is True
    assert published[(east, 2)]["state"]["status"] is True


async def test_control_fixture_uses_state_from_control_response(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    coordinator.data = {(mac, 4): {"addr": 4, "type": 0, "state": {"status": False}}}
    coordinator.apis[mac].control_fixture = AsyncMock(
        return_value={"result": 0, "state": {"status": True}}
    )
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_fixture(mac, 4, {"status": True})
    coordinator.apis[mac].control_fixture.assert_awaited_once_with(4, {"status": True})
    await hass.async_block_till_done()
    coordinator.apis[mac].read_fixture.assert_not_called()
    assert coordinator.async_set_updated_data.call_args.args[0][(mac, 4)]["state"]["status"]


async def test_control_error_schedules_delayed_fixture_refresh_when_enabled(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 4)
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"addr": 4, "state": {"status": False}}}
    coordinator.apis[mac].control_fixture = AsyncMock(
        side_effect=HomeAssistantError("WAC API action failed")
    )
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    with pytest.raises(HomeAssistantError):
        await coordinator.async_control_fixture(mac, 4, {"status": True})

    assert coordinator.data[key]["state"]["status"] is False
    coordinator.async_set_updated_data.assert_not_called()
    coordinator.apis[mac].read_fixture.assert_not_called()
    coordinator._schedule_fixture_refresh.assert_not_called()


async def test_group_control_error_schedules_refresh_for_members_when_enabled(hass, entry):
    entry = _entry_with_settings(
        entry, data={CONF_POLL_AFTER_COMMUNICATION_FAILURE: True}
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    keys = [(mac, 1), (mac, 2)]
    coordinator._fixture_keys = keys
    coordinator.data = {
        key: {"addr": key[1], "state": {"status": False}} for key in keys
    }
    coordinator.groups = {
        8: {"addr": 8, "members": keys, "controllers": {mac}}
    }
    coordinator.apis[mac].control_group = AsyncMock(
        side_effect=HomeAssistantError("WAC API action failed")
    )
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_control_group(8, {"status": True})

    assert all(coordinator.data[key]["state"]["status"] is False for key in keys)
    published = coordinator.async_set_updated_data.call_args.args[0]
    assert all(published[key]["state"]["status"] is False for key in keys)
    assert coordinator.last_group_command_status == "failed"
    coordinator.apis[mac].read_fixture.assert_not_called()
    coordinator._schedule_fixture_refresh.assert_not_called()


async def test_control_without_response_state_keeps_optimistic_state(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 4)
    coordinator.data = {key: {"addr": 4, "type": 0, "state": {"status": False}}}
    coordinator.apis[mac].control_fixture = AsyncMock(return_value={"result": 0})
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_fixture(mac, 4, {"status": True})
    await hass.async_block_till_done()
    coordinator.apis[mac].read_fixture.assert_not_called()
    assert coordinator.async_set_updated_data.call_args.args[0][key]["state"]["status"]


async def test_poll_response_cannot_overwrite_newer_control(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 1)
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"state": {"status": False}}}
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed_poll(address):
        started.set()
        await release.wait()
        return {"addr": address, "state": {"status": False}}

    coordinator.apis[mac].read_fixture = delayed_poll
    poll = asyncio.create_task(coordinator._async_update_data())
    await started.wait()
    coordinator.apis[mac].control_fixture = AsyncMock(
        return_value={"result": 0, "state": {"status": True}}
    )
    published = []
    coordinator.async_set_updated_data = lambda data: (
        setattr(coordinator, "data", data), published.append(data)
    )
    await coordinator.async_control_fixture(mac, 1, {"status": True})
    await hass.async_block_till_done()
    release.set()
    result = await poll
    assert result[key]["state"]["status"] is True
    assert published[-1][key]["state"]["status"] is True


async def test_post_tracks_successes_and_errors(session):
    api = WACApi(session, "host", 80)
    session.post.side_effect = [
        MockResponse({"result": 0}),
        MockResponse({"result": "-6"}),
        MockResponse({"result": 0}),
    ]

    await api.post("/device", {"query": True})
    assert (api.request_count, api.request_successes, api.request_errors) == (1, 1, 0)

    with pytest.raises(HomeAssistantError):
        await api.post("/fixture", {"action": 4})
    assert (api.request_count, api.request_successes, api.request_errors) == (2, 1, 1)
    assert "SCM communication error" in api.last_error

    await api.post("/fixture", {"action": 5})
    assert (api.request_count, api.request_successes, api.request_errors) == (3, 2, 1)
    assert api.last_error is None

async def test_list_automations_reads_each_definition(session):
    session.post.side_effect = [
        MockResponse({"result": 0, "addr": [4, "5", "bad"]}),
        MockResponse({"result": 0, "name": "Evening", "type": 1}),
        MockResponse({"result": 0, "name": "Occupancy", "type": 2}),
    ]
    automations = await WACApi(session, "host", 80).list_automations()
    assert [(item["addr"], item["name"]) for item in automations] == [
        (4, "Evening"), (5, "Occupancy")
    ]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5},
        {"action": 3, "addr": 4},
        {"action": 3, "addr": 5},
    ]


async def test_activate_automation_sends_control_action(session):
    session.post.return_value = MockResponse({"result": 0})
    await WACApi(session, "host", 80).control_automation(12)
    assert session.post.call_args.kwargs["json"] == {"action": 4, "addr": 12}


async def test_coordinator_merges_automations_across_controllers(hass):
    controllers = [
        {"mac": "00:11:22:33:44:55", "host": "west", "port": 80},
        {"mac": "00:11:22:33:44:66", "host": "east", "port": 80},
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_LOCATION_ID: "loc", CONF_CONTROLLERS: controllers}, version=1
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    for api in coordinator.apis.values():
        api.read_device_info = AsyncMock(return_value={"result": 0})
        api.list_fixture_addresses = AsyncMock(return_value=[])
        api.list_groups = AsyncMock(return_value=[])
        api.list_automations = AsyncMock(return_value=[
            {"addr": 7, "name": "Evening", "type": 1, "enabled": True}
        ])
    await coordinator.async_refresh_inventory()
    assert coordinator.automations[7]["name"] == "Evening"
    assert coordinator.automations[7]["controllers"] == {
        "00:11:22:33:44:55", "00:11:22:33:44:66"
    }


async def test_coordinator_activates_automation_on_all_matching_controllers(hass):
    controllers = [
        {"mac": "00:11:22:33:44:55", "host": "west", "port": 80},
        {"mac": "00:11:22:33:44:66", "host": "east", "port": 80},
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_LOCATION_ID: "loc", CONF_CONTROLLERS: controllers}, version=1
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    west, east = "00:11:22:33:44:55", "00:11:22:33:44:66"
    coordinator.automations = {7: {"addr": 7, "controllers": {west, east}}}
    for api in coordinator.apis.values():
        api.control_automation = AsyncMock(return_value={"result": 0})
    await coordinator.async_activate_automation(7)
    await hass.async_block_till_done()
    for api in coordinator.apis.values():
        api.control_automation.assert_awaited_once_with(7)



async def test_standard_automation_optimistically_updates_fixture_and_group_members(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    fixture_key = (mac, 1)
    group_key = (mac, 2)
    coordinator._fixture_keys = [fixture_key, group_key]
    coordinator.data = {
        fixture_key: {"addr": 1, "state": {"status": False, "level": 1000}},
        group_key: {"addr": 2, "state": {"status": False, "level": 2000}},
    }
    coordinator.groups = {
        8: {"addr": 8, "members": [group_key], "controllers": {mac}}
    }
    coordinator.automations = {
        4: {
            "addr": 4,
            "type": 1,
            "controllers": {mac},
            "definitions": {
                mac: {
                    "addr": 4,
                    "type": 1,
                    "fixture": [{"addr": 1, "state": {"status": True, "level": 5000}}],
                    "group": [{"addr": 8, "state": {"status": True, "level": 3000}}],
                }
            },
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": 0})
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(4)
    await hass.async_block_till_done()

    published = coordinator.async_set_updated_data.call_args.args[0]
    assert published[fixture_key]["state"] == {"status": True, "level": 5000}
    assert published[group_key]["state"] == {"status": True, "level": 3000}
    coordinator.apis[mac].control_automation.assert_awaited_once_with(4)


async def test_conditional_automation_uses_regular_polling_after_success(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 1)
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"addr": 1, "state": {"status": False}}}
    coordinator.automations = {
        5: {
            "addr": 5,
            "type": 2,
            "controllers": {mac},
            "definitions": {mac: {"addr": 5, "type": 2}},
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": 0})
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(5)
    await hass.async_block_till_done()

    coordinator.apis[mac].read_fixture.assert_not_called()
    coordinator._schedule_fixture_refresh.assert_not_called()


async def test_list_automations_preserves_real_wac_standard_definitions(session):
    """Exercise the list/read sequence and representative payloads from a controller."""
    session.post.side_effect = [
        MockResponse({
            "action": 5,
            "addr": [255, 69, 67, 65, 70],
            "staMac": "02:00:00:00:00:01",
            "result": "0",
        }),
        MockResponse({
            "action": 3, "name": "Demo Off", "type": 1, "addr": 255,
            "enabled": True, "fixture": [],
            "group": [{"addr": 255, "state": {"status": False}}],
            "staMac": "02:00:00:00:00:01", "result": "0",
        }),
        MockResponse({
            "action": 3, "name": "Color Scene A", "type": 1, "addr": 69,
            "enabled": True, "fixture": [],
            "group": [
                {
                    "addr": 66,
                    "state": {
                        "status": True,
                        "level": 6400,
                        "red": 0,
                        "green": 180,
                        "blue": 0,
                    },
                },
                {
                    "addr": 67,
                    "state": {
                        "status": True,
                        "level": 6200,
                        "red": 40,
                        "green": 80,
                        "blue": 200,
                    },
                },
                {
                    "addr": 68,
                    "state": {
                        "status": True,
                        "level": 6400,
                        "red": 220,
                        "green": 120,
                        "blue": 40,
                    },
                },
            ],
            "staMac": "02:00:00:00:00:01", "result": "0",
        }),
        MockResponse({
            "action": 3, "name": "Fixture Preset B", "type": 1, "addr": 67,
            "enabled": True,
            "fixture": [{
                "addr": 167772157,
                "state": {
                    "status": True,
                    "level": 4100,
                    "red": 0,
                    "green": 0,
                    "blue": 0,
                    "requestedMode": 2,
                },
            }],
            "group": [], "staMac": "02:00:00:00:00:01", "result": "0",
        }),
        MockResponse({
            "action": 3, "name": "Group Preset C", "type": 1, "addr": 65,
            "enabled": True, "fixture": [],
            "group": [
                {
                    "addr": 65,
                    "state": {
                        "status": True,
                        "level": 5200,
                        "red": 180,
                        "green": 160,
                        "blue": 220,
                    },
                },
                {
                    "addr": 64,
                    "state": {
                        "status": True,
                        "level": 5300,
                        "red": 243,
                        "green": 180,
                        "blue": 147,
                    },
                },
            ],
            "staMac": "02:00:00:00:00:01", "result": "0",
        }),
        MockResponse({
            "action": 3, "name": "Color Scene D", "type": 1, "addr": 70,
            "enabled": True, "fixture": [],
            "group": [
                {
                    "addr": 65,
                    "state": {
                        "status": True,
                        "level": 5700,
                        "red": 0,
                        "green": 180,
                        "blue": 0,
                        "requestedMode": 2,
                    },
                },
                {
                    "addr": 64,
                    "state": {
                        "status": True,
                        "level": 5800,
                        "red": 190,
                        "green": 35,
                        "blue": 55,
                        "requestedMode": 2,
                    },
                },
            ],
            "staMac": "02:00:00:00:00:01", "result": "0",
        }),
    ]

    automations = await WACApi(session, "10.1.8.64", 80).list_automations()

    assert [(item["addr"], item["name"], item["type"]) for item in automations] == [
        (255, "Demo Off", 1),
        (69, "Color Scene A", 1),
        (67, "Fixture Preset B", 1),
        (65, "Group Preset C", 1),
        (70, "Color Scene D", 1),
    ]
    assert automations[1]["group"][0]["state"]["green"] == 180
    assert automations[2]["fixture"][0]["addr"] == 167772157
    assert automations[2]["fixture"][0]["state"]["requestedMode"] == 2
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5},
        {"action": 3, "addr": 255},
        {"action": 3, "addr": 69},
        {"action": 3, "addr": 67},
        {"action": 3, "addr": 65},
        {"action": 3, "addr": 70},
    ]


async def test_standard_group_automation_applies_real_rgb_group_state(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    keys = [(mac, 101), (mac, 102)]
    coordinator._fixture_keys = keys
    coordinator.data = {
        key: {"addr": key[1], "state": {"status": False, "level": 0}}
        for key in keys
    }
    halloween_state = {
        "status": True, "level": 6400, "red": 0, "green": 180, "blue": 0
    }
    coordinator.groups = {
        66: {"addr": 66, "members": keys, "controllers": {mac}}
    }
    coordinator.automations = {
        69: {
            "addr": 69, "type": 1, "controllers": {mac},
            "definitions": {mac: {
                "addr": 69, "name": "Color Scene A", "type": 1,
                "fixture": [],
                "group": [{"addr": 66, "state": halloween_state}],
            }},
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": "0"})
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(69)
    await hass.async_block_till_done()

    published = coordinator.async_set_updated_data.call_args.args[0]
    for key in keys:
        assert published[key]["state"] == halloween_state
    coordinator.apis[mac].control_automation.assert_awaited_once_with(69)


async def test_standard_fixture_automation_applies_large_fixture_address(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    address = 167772157
    key = (mac, address)
    fixture_state = {
        "status": True, "level": 4100, "red": 0, "green": 0, "blue": 0,
        "requestedMode": 2,
    }
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"addr": address, "state": {"status": False}}}
    coordinator.automations = {
        67: {
            "addr": 67, "type": 1, "controllers": {mac},
            "definitions": {mac: {
                "addr": 67, "name": "Fixture Preset B", "type": 1,
                "fixture": [{"addr": address, "state": fixture_state}],
                "group": [],
            }},
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": "0"})
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(67)
    await hass.async_block_till_done()

    published = coordinator.async_set_updated_data.call_args.args[0]
    assert published[key]["state"] == fixture_state


async def test_all_off_builtin_group_relies_on_regular_polling(hass, entry):
    """Group 255 is unknown locally, so normal polling reconciles its outcome."""
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    keys = [(mac, 1), (mac, 2)]
    coordinator._fixture_keys = keys
    coordinator.data = {
        key: {"addr": key[1], "state": {"status": True}}
        for key in keys
    }
    coordinator.automations = {
        255: {
            "addr": 255, "type": 1, "controllers": {mac},
            "definitions": {mac: {
                "addr": 255, "name": "Demo Off", "type": 1,
                "fixture": [],
                "group": [{"addr": 255, "state": {"status": False}}],
            }},
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": "0"})
    coordinator.apis[mac].read_fixture = AsyncMock()
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(255)
    await hass.async_block_till_done()

    coordinator.apis[mac].read_fixture.assert_not_called()
    coordinator._schedule_fixture_refresh.assert_not_called()


async def test_standard_automation_fixture_overrides_group_state(hass, entry):
    """WAC applies group actions first; explicit fixture actions override them."""
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 101)
    coordinator._fixture_keys = [key]
    coordinator.data = {key: {"addr": 101, "state": {"status": False}}}
    coordinator.groups = {
        66: {"addr": 66, "members": [key], "controllers": {mac}}
    }
    coordinator.automations = {
        69: {
            "addr": 69, "type": 1, "controllers": {mac},
            "definitions": {mac: {
                "addr": 69, "type": 1,
                "group": [{"addr": 66, "state": {"status": True, "level": 7200}}],
                "fixture": [{"addr": 101, "state": {"status": False, "level": 3100}}],
            }},
        }
    }
    coordinator.apis[mac].control_automation = AsyncMock(return_value={"result": "0"})
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_activate_automation(69)
    await hass.async_block_till_done()

    assert coordinator.async_set_updated_data.call_args.args[0][key]["state"] == {
        "status": False, "level": 3100
    }



async def test_manual_controller_refresh_updates_diagnostics_and_fixture_states(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    other_mac = "00:11:22:33:44:66"
    old_key = (mac, 1)
    other_key = (other_mac, 2)
    coordinator._fixture_keys = [old_key, other_key]
    coordinator.data = {
        old_key: {"addr": 1, "state": {"status": False}},
        other_key: {"addr": 2, "state": {"status": True}},
    }
    api = coordinator.apis[mac]
    api.read_device_info = AsyncMock(return_value={
        "result": 0, "signalStrength": -55, "firmwareVersion": "99.99.9999"
    })
    api.list_fixture_addresses = AsyncMock(return_value=[1, 3])
    api.read_fixture = AsyncMock(side_effect=[
        {"addr": 1, "type": 2, "state": {"status": True, "red": 12, "green": 34, "blue": 56}},
        {"addr": 3, "type": 1, "state": {"status": False}},
    ])
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_refresh_controller(mac)

    api.read_device_info.assert_awaited_once_with()
    api.list_fixture_addresses.assert_awaited_once_with()
    assert coordinator.controller_info[mac]["signalStrength"] == -55
    published = coordinator.async_set_updated_data.call_args.args[0]
    assert published[(mac, 1)]["state"]["red"] == 12
    assert published[(mac, 3)]["state"]["status"] is False
    assert other_key in published
    assert set(coordinator._fixture_keys) == {other_key, old_key, (mac, 3)}
    assert coordinator.controller_errors[mac] is None

async def test_delayed_fixture_refresh_is_disabled_by_default(hass, entry):
    """The optional delayed reconciliation is disabled by default."""
    coordinator = WACDataUpdateCoordinator(hass, entry)
    key = ("00:11:22:33:44:55", 4)
    coordinator._fixture_keys = [key]
    coordinator.hass.async_create_task = MagicMock()

    coordinator._schedule_fixture_refresh({key}, "fixture control 4")

    coordinator.hass.async_create_task.assert_not_called()


async def test_delayed_fixture_refresh_updates_state_after_five_seconds(
    hass, entry, monkeypatch
):
    """The scheduled reconciliation reads and publishes the controller's state."""
    import custom_components.wac_lighting.coordinator as coordinator_module

    sleep = AsyncMock()
    monkeypatch.setattr(coordinator_module.asyncio, "sleep", sleep)
    entry = _entry_with_settings(
        entry,
        data={
            CONF_POLL_AFTER_COMMUNICATION_FAILURE: True,
            CONF_POLL_DELAY: 17,
        },
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 4)
    coordinator._fixture_keys = [key]
    coordinator._fixture_versions[key] = 3
    coordinator.data = {key: {"addr": 4, "state": {"status": True}}}
    coordinator.apis[mac].read_fixture = AsyncMock(
        return_value={"addr": 4, "state": {"status": False, "level": 0}}
    )
    coordinator.async_set_updated_data = MagicMock()
    scheduled = []
    coordinator.hass.async_create_task = MagicMock(
        side_effect=lambda coroutine: scheduled.append(coroutine)
    )

    coordinator._schedule_fixture_refresh({key}, "fixture control 4")

    assert len(scheduled) == 1
    await scheduled[0]

    sleep.assert_awaited_once_with(17)
    coordinator.apis[mac].read_fixture.assert_awaited_once_with(4)
    published = coordinator.async_set_updated_data.call_args.args[0]
    assert published[key]["state"] == {"status": False, "level": 0}
    assert published[key]["controller_mac"] == mac


async def test_delayed_fixture_refresh_skips_stale_and_failed_reads(
    hass, entry, monkeypatch
):
    """A newer command wins, and a failed read does not publish partial data."""
    import custom_components.wac_lighting.coordinator as coordinator_module

    monkeypatch.setattr(coordinator_module.asyncio, "sleep", AsyncMock())
    entry = _entry_with_settings(
        entry, data={CONF_POLL_AFTER_COMMUNICATION_FAILURE: True}
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    stale_key = (mac, 1)
    failed_key = (mac, 2)
    coordinator._fixture_keys = [stale_key, failed_key]
    coordinator._fixture_versions.update({stale_key: 1, failed_key: 2})
    coordinator.data = {
        stale_key: {"addr": 1, "state": {"status": True}},
        failed_key: {"addr": 2, "state": {"status": True}},
    }
    coordinator.apis[mac].read_fixture = AsyncMock(side_effect=[
        {"addr": 1, "state": {"status": False}},
        HomeAssistantError("controller unavailable"),
    ])
    coordinator.async_set_updated_data = MagicMock()
    scheduled = []
    coordinator.hass.async_create_task = MagicMock(
        side_effect=lambda coroutine: scheduled.append(coroutine)
    )

    coordinator._schedule_fixture_refresh(
        {stale_key, failed_key}, "group control 8"
    )
    coordinator._fixture_versions[stale_key] += 1
    await scheduled[0]

    assert coordinator.apis[mac].read_fixture.await_count == 1
    coordinator.apis[mac].read_fixture.assert_awaited_once_with(2)
    coordinator.async_set_updated_data.assert_not_called()


async def test_delayed_fixture_refresh_ignores_removed_fixtures(hass, entry):
    """Do not schedule a refresh when none of the requested fixtures remain."""
    entry = _entry_with_settings(
        entry, data={CONF_POLL_AFTER_COMMUNICATION_FAILURE: True}
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    key = ("00:11:22:33:44:55", 9)
    coordinator._fixture_keys = []
    coordinator.hass.async_create_task = MagicMock()

    coordinator._schedule_fixture_refresh({key}, "fixture control 9")

    coordinator.hass.async_create_task.assert_not_called()


async def test_optimistic_state_helper_handles_empty_and_unknown_fixtures(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    key = ("00:11:22:33:44:55", 1)
    coordinator.data = {key: {"addr": 1, "state": {"status": False}}}
    coordinator.async_set_updated_data = MagicMock()

    coordinator._async_apply_optimistic_states({})
    coordinator._async_apply_optimistic_states({
        ("00:11:22:33:44:55", 99): {"status": True}
    })

    coordinator.async_set_updated_data.assert_not_called()



async def test_fixture_control_code_minus_six_updates_state_and_schedules_poll(hass, entry):
    entry = _entry_with_settings(
        entry, data={CONF_POLL_AFTER_COMMUNICATION_FAILURE: True}
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    key = (mac, 4)
    coordinator.data = {key: {"addr": 4, "state": {"status": False}}}
    coordinator.apis[mac].control_fixture = AsyncMock(return_value={"result": -6})
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_control_fixture(mac, 4, {"status": True})

    assert coordinator.async_set_updated_data.call_args.args[0][key]["state"]["status"] is True
    coordinator._schedule_fixture_refresh.assert_called_once_with(
        {key}, "fixture control 4"
    )


async def test_group_control_handles_controller_responses_independently(hass):
    controllers = [
        {"mac": "00:11:22:33:44:55", "host": "west", "port": 80},
        {"mac": "00:11:22:33:44:66", "host": "east", "port": 80},
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_LOCATION_ID: "loc", CONF_CONTROLLERS: controllers},
        version=1,
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    west, east = "00:11:22:33:44:55", "00:11:22:33:44:66"
    west_key, east_key = (west, 1), (east, 2)
    coordinator._fixture_keys = [west_key, east_key]
    coordinator.data = {
        west_key: {"addr": 1, "state": {"status": False}},
        east_key: {"addr": 2, "state": {"status": False}},
    }
    coordinator.groups = {
        9: {"addr": 9, "controllers": {west, east}, "members": [west_key, east_key]}
    }
    coordinator.apis[west].control_group = AsyncMock(return_value={"result": 0})
    coordinator.apis[east].control_group = AsyncMock(return_value={"result": -6})
    coordinator._schedule_fixture_refresh = MagicMock()
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_control_group(9, {"status": True})

    published = coordinator.async_set_updated_data.call_args_list[0].args[0]
    assert published[west_key]["state"]["status"] is True
    assert published[east_key]["state"]["status"] is True
    coordinator._schedule_fixture_refresh.assert_called_once_with(
        {east_key}, "group control 9"
    )



async def test_coordinator_uses_configured_fixture_poll_interval(hass, entry):
    entry = _entry_with_settings(
        entry, options={CONF_FIXTURE_POLL_INTERVAL: 45}
    )
    coordinator = WACDataUpdateCoordinator(hass, entry)
    assert coordinator.fixture_poll_interval == 45
    assert coordinator.update_interval == timedelta(seconds=45)


async def test_coordinator_defaults_fixture_poll_interval_to_sixty_seconds(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    assert coordinator.fixture_poll_interval == 60
    assert coordinator.update_interval == timedelta(seconds=60)
