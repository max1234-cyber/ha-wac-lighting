"""JSON-backed contract tests for the WAC controller REST API."""
from __future__ import annotations

from unittest.mock import MagicMock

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


async def test_fixture_inventory_uses_address_list_then_batched_read(session, wac_api_response):
    session.post.side_effect = [
        FixtureResponse(wac_api_response("fixture_address_list.json")),
        FixtureResponse(wac_api_response("fixture_read_batch.json")),
    ]

    fixtures = await WACApi(session, "192.0.2.10", 80).list_fixtures()

    assert [fixture["addr"] for fixture in fixtures] == [4101, 4102, 4103]
    assert fixtures[1]["state"]["colormode"] == "RGB"
    assert fixtures[2]["state"]["colorTempLevel"] == 5
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5},
        {"action": 3, "addr": [4101, 4102, 4103]},
    ]


async def test_single_fixture_read_accepts_flat_response(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_read_single.json"))

    fixture = await WACApi(session, "192.0.2.10", 80).read_fixture(4101)

    assert fixture["addr"] == 4101
    assert fixture["state"]["level"] == 6400
    assert session.post.call_args.kwargs["json"] == {"action": 3, "addr": 4101}


async def test_group_inventory_uses_list_then_details(session, wac_api_response):
    session.post.side_effect = [
        FixtureResponse(wac_api_response("group_address_list.json")),
        FixtureResponse(wac_api_response("group_read.json")),
    ]

    groups = await WACApi(session, "192.0.2.10", 80).list_groups()

    assert groups == [
        {"addr": 4201, "name": "Front beds", "fixture": [4101, 4102]}
    ]
    assert [call.kwargs["json"] for call in session.post.call_args_list] == [
        {"action": 5},
        {"action": 3, "addr": [4201]},
    ]


async def test_fixture_control_action_four_payload_and_response(session, wac_api_response):
    session.post.return_value = FixtureResponse(wac_api_response("fixture_control_success.json"))

    response = await WACApi(session, "192.0.2.10", 80).control_fixture(
        4101, {"status": True, "level": 6000}
    )

    assert response["result"] == "0"
    assert response["action"] == 4
    assert response["state"] == {
        "status": False,
        "level": 6017,
        "online": True,
        "mode": 4,
        "colormode": "DIM",
        "requestedMode": 1,
    }
    assert session.post.call_args.kwargs["json"] == {
        "action": 4,
        "addr": 4101,
        "state": {"status": True, "level": 6000},
    }
