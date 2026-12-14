"""JSON-backed contract tests for the WAC controller REST API."""
from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.wac_lighting.coordinator import WACApi


class FixtureResponse:
    """Minimal aiohttp response context manager returning a stored JSON body."""

    status = 200

    def __init__(self, body):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def json(self, content_type=None):
        return self.body


async def test_device_info_uses_device_query(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("device_info.json"))
    result = await WACApi(session, "192.0.2.10", 80).read_device_info()
    assert result["deviceName"] == "Sample Garden Controller"
    assert session.post.call_args.kwargs["json"] == {"query": True}


async def test_fixture_inventory_addresses_are_read_separately(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_address_list.json"))
    addresses = await WACApi(session, "192.0.2.10", 80).list_fixture_addresses()
    assert addresses == [4101, 4102, 4103]
    assert session.post.call_args.kwargs["json"] == {"action": 5}


async def test_single_fixture_read_uses_one_address_and_accepts_flat_response(
    session, wac_api_response
):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_read_single.json"))
    fixture = await WACApi(session, "192.0.2.10", 80).read_fixture(4101)
    assert fixture["addr"] == 4101
    assert fixture["state"]["level"] == 6400
    assert session.post.call_args.kwargs["json"] == {"action": 3, "addr": [4101]}


async def test_single_fixture_read_accepts_fixture_array(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_read_batch.json"))
    fixture = await WACApi(session, "192.0.2.10", 80).read_fixture(4102)
    assert fixture["addr"] == 4102
    assert fixture["state"]["colormode"] == "RGB"
    assert session.post.call_args.kwargs["json"] == {"action": 3, "addr": [4102]}


async def test_group_inventory_uses_list_then_details(session, wac_api_response):
    session.post.side_effect = [
        FixtureResponse(wac_api_response("group_address_list.json")),
        FixtureResponse(wac_api_response("group_read.json")),
    ]
    groups = await WACApi(session, "192.0.2.10", 80).list_groups()
    assert groups == [{"addr": 4201, "name": "Front beds", "fixture": [4101, 4102]}]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5}, {"action": 3, "addr": [4201]}
    ]


async def test_fixture_control_action_four_payload_and_response(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_control_success.json"))
    response = await WACApi(session, "192.0.2.10", 80).control_fixture(
        4101, {"status": True, "level": 6000}
    )
    assert response["result"] == "0"
    assert response["action"] == 4
    assert response["state"]["level"] == 6017
    assert session.post.call_args.kwargs["json"] == {
        "action": 4, "addr": 4101, "state": {"status": True, "level": 6000}
    }



async def test_fixture_command_preserves_scm_communication_error(session):
    api = WACApi(session, "192.0.2.10", 80)
    session.post.return_value = FixtureResponse({"result": -6, "action": 4})
    response = await api.control_fixture(4101, {"status": True})
    assert response["result"] == -6
    assert api.request_errors == 1
    assert api.request_successes == 0
    assert "SCM communication error" in api.last_error


async def test_read_request_still_rejects_scm_communication_error(session):
    api = WACApi(session, "192.0.2.10", 80)
    session.post.return_value = FixtureResponse({"result": "-6", "action": 3})
    with pytest.raises(HomeAssistantError, match="SCM communication error"):
        await api.read_fixture(4101)
    assert api.request_errors == 1
