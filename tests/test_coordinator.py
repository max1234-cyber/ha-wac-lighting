"""Tests for the WAC REST API client and location coordinator."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientError
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import CONF_CONTROLLERS, CONF_LOCATION_ID, DOMAIN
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
    for api in coordinator.apis.values():
        api.control_group.assert_awaited_once_with(9, {"status": True})
    published = coordinator.async_set_updated_data.call_args.args[0]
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
    coordinator.apis[mac].read_fixture.assert_not_called()
    assert coordinator.async_set_updated_data.call_args.args[0][(mac, 4)]["state"]["status"]


async def test_control_falls_back_to_single_fixture_query(hass, entry):
    coordinator = WACDataUpdateCoordinator(hass, entry)
    mac = "00:11:22:33:44:55"
    coordinator.data = {(mac, 4): {"addr": 4, "type": 0, "state": {"status": False}}}
    coordinator.apis[mac].control_fixture = AsyncMock(return_value={"result": 0})
    coordinator.apis[mac].read_fixture = AsyncMock(
        return_value={"addr": 4, "state": {"status": True}}
    )
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_fixture(mac, 4, {"status": True})
    coordinator.apis[mac].read_fixture.assert_awaited_once_with(4)
    assert coordinator.async_set_updated_data.call_args.args[0][(mac, 4)]["state"]["status"]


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
