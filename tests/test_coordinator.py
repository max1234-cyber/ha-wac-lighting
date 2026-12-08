"""Tests for the WAC REST API client and data coordinator."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

from aiohttp import ClientError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

import pytest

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


async def test_post_sends_json_and_returns_success(session):
    session.post.return_value = MockResponse({"result": 0, "ok": True})
    api = WACApi(session, "10.1.8.64", 80)
    result = await api.post("/fixture", {"action": 5})
    assert result == {"result": 0, "ok": True}
    session.post.assert_called_once()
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


async def test_coordinator_polls_every_60_seconds(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    assert coordinator.update_interval == timedelta(seconds=60)


async def test_list_fixtures_reads_addresses(session):
    session.post.side_effect = [
        MockResponse({"result": 0, "addr": [1, 2, 3]}),
        MockResponse(
            {
                "result": 0,
                "fixture": [{"addr": 1}, {"addr": 2}, None, {"name": "missing"}],
            }
        ),
    ]
    fixtures = await WACApi(session, "host", 80).list_fixtures()
    assert fixtures == [{"addr": 1}, {"addr": 2}]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5},
        {"action": 3, "addr": [1, 2, 3]},
    ]


async def test_list_groups_reads_details_and_excludes_builtin_group(session):
    session.post.side_effect = [
        MockResponse({"result": 0, "addr": [255, 10, 11]}),
        MockResponse({"result": 0, "group": [
            {"addr": 10, "name": "Front yard", "fixture": [1, 2]},
            {"addr": 11, "name": "Path", "fixture": [3]},
        ]}),
    ]
    groups = await WACApi(session, "host", 80).list_groups()
    assert groups == [
        {"addr": 10, "name": "Front yard", "fixture": [1, 2]},
        {"addr": 11, "name": "Path", "fixture": [3]},
    ]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5}, {"action": 3, "addr": [10, 11]}
    ]


async def test_list_fixtures_empty_inventory_skips_read(session):
    session.post.return_value = MockResponse({"result": 0, "addr": []})
    assert await WACApi(session, "host", 80).list_fixtures() == []
    session.post.assert_called_once()


async def test_list_fixtures_rejects_invalid_address_list(session):
    session.post.return_value = MockResponse({"result": 0, "addr": "1,2"})
    with pytest.raises(HomeAssistantError, match="address list"):
        await WACApi(session, "host", 80).list_fixtures()


async def test_read_fixture_supports_single_and_multi_fixture_responses(session):
    session.post.side_effect = [
        MockResponse(
            {
                "result": 0,
                "addr": 7,
                "name": "Path",
                "type": 0,
                "state": {"status": True},
            }
        ),
        MockResponse({"result": 0, "fixture": [{"addr": 7, "state": {"status": False}}]}),
    ]
    api = WACApi(session, "host", 80)
    single = await api.read_fixture(7)
    multi = await api.read_fixture(7)
    assert single["addr"] == 7
    assert single["state"] == {"status": True}
    assert multi["state"] == {"status": False}


async def test_read_fixture_raises_when_address_missing(session):
    session.post.return_value = MockResponse({"result": 0, "fixture": []})
    with pytest.raises(HomeAssistantError, match="did not return fixture"):
        await WACApi(session, "host", 80).read_fixture(7)


async def test_coordinator_maps_fixture_addresses_and_skips_bad_values(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.api.list_fixtures = AsyncMock(
        return_value=[{"addr": "1", "type": 0}, {"addr": "bad"}, {"type": 2}]
    )
    coordinator.api.list_groups = AsyncMock(return_value=[])
    assert await coordinator._async_update_data() == {1: {"addr": "1", "type": 0}}


async def test_coordinator_wraps_update_errors(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.api.list_fixtures = AsyncMock(side_effect=HomeAssistantError("offline"))
    with pytest.raises(UpdateFailed, match="offline"):
        await coordinator._async_update_data()


async def test_group_control_refreshes_member_fixture_states(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.data = {1: {"addr": 1, "state": {"status": False}}}
    coordinator.groups = {9: {"addr": 9, "fixture": [1]}}
    coordinator.api.control_group = AsyncMock()
    coordinator.api.read_fixtures = AsyncMock(return_value=[{"addr": 1, "state": {"status": True}}])
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_group(9, {"status": True})
    coordinator.api.control_group.assert_awaited_once_with(9, {"status": True})
    coordinator.api.read_fixtures.assert_awaited_once_with([1])
    coordinator.async_set_updated_data.assert_called_once_with(
        {1: {"addr": 1, "state": {"status": True}}}
    )


async def test_control_uses_state_from_action_four_response(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.data = {4: {"addr": 4, "type": 0, "state": {"status": False}}}
    coordinator.api.control_fixture = AsyncMock(
        return_value={"result": 0, "state": {"status": True}}
    )
    coordinator.api.read_fixture = AsyncMock()
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_fixture(4, {"status": True})
    coordinator.api.read_fixture.assert_not_called()
    coordinator.async_set_updated_data.assert_called_once_with(
        {4: {"addr": 4, "type": 0, "state": {"status": True}}}
    )


async def test_control_falls_back_to_action_three_when_action_four_omits_state(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.data = {4: {"addr": 4, "type": 0, "state": {"status": False}}}
    coordinator.api.control_fixture = AsyncMock(return_value={"result": 0})
    coordinator.api.read_fixture = AsyncMock(return_value={"addr": 4, "state": {"status": True}})
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_control_fixture(4, {"status": True})
    coordinator.api.read_fixture.assert_awaited_once_with(4)
    coordinator.async_set_updated_data.assert_called_once_with(
        {4: {"addr": 4, "type": 0, "state": {"status": True}}}
    )


async def test_control_rejects_missing_resulting_state(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    coordinator.data = {4: {"addr": 4, "type": 0}}
    coordinator.api.control_fixture = AsyncMock(return_value={"result": 0})
    coordinator.api.read_fixture = AsyncMock(return_value={"addr": 4})
    with pytest.raises(HomeAssistantError, match="did not return state"):
        await coordinator.async_control_fixture(4, {"status": True})



async def test_coordinator_serializes_control_commands_on_one_controller(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    calls = []

    async def control_fixture(address, state):
        calls.append(("start", address))
        if address == 1:
            first_started.set()
            await release_first.wait()
        calls.append(("end", address))
        return {"result": 0, "state": state}

    coordinator.api.control_fixture = control_fixture

    first = asyncio.create_task(
        coordinator.async_control_fixture(1, {"status": True})
    )
    await first_started.wait()
    second = asyncio.create_task(
        coordinator.async_control_fixture(2, {"status": True})
    )
    await asyncio.sleep(0)

    assert calls == [("start", 1)]

    release_first.set()
    await asyncio.gather(first, second)

    assert calls == [
        ("start", 1),
        ("end", 1),
        ("start", 2),
        ("end", 2),
    ]


async def test_coordinator_serializes_inventory_requests_on_one_controller(hass):
    coordinator = WACDataUpdateCoordinator(hass, "host", 80)
    calls = []

    async def list_fixtures():
        calls.append("fixtures")
        return []

    async def list_groups():
        calls.append("groups")
        return []

    coordinator.api.list_fixtures = list_fixtures
    coordinator.api.list_groups = list_groups

    await coordinator._async_update_data()

    assert calls == ["fixtures", "groups"]


async def test_api_serializes_overlapping_post_requests(session):
    import asyncio

    active = 0
    maximum_active = 0

    class DelayedResponse(MockResponse):
        async def __aenter__(self):
            nonlocal active, maximum_active
            active += 1
            maximum_active = max(maximum_active, active)
            await asyncio.sleep(0)
            return self

        async def __aexit__(self, *args):
            nonlocal active
            active -= 1

    session.post.side_effect = [
        DelayedResponse({"result": 0}),
        DelayedResponse({"result": 0}),
    ]
    api = WACApi(session, "host", 80)

    await asyncio.gather(
        api.post("/fixture", {"action": 4, "addr": 1}),
        api.post("/fixture", {"action": 4, "addr": 2}),
    )

    assert maximum_active == 1
