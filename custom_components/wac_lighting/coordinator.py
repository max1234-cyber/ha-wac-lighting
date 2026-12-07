"""Coordinator and local REST API client for WAC Lighting."""
from __future__ import annotations
import asyncio
import logging
from typing import Any
from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from .const import CONF_HOST, CONF_PORT, DOMAIN
_LOGGER = logging.getLogger(__name__)

class WACApi:
    """Small client for the WAC local REST API."""
    def __init__(self, session: ClientSession, host: str, port: int) -> None:
        self._session = session
        self._url = f"http://{host}:{port}"

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON request to the transformer."""
        try:
            async with self._session.post(f"{self._url}{path}", json=payload, timeout=ClientTimeout(total=10)) as response:
                response.raise_for_status()
                data = await response.json(content_type=None)
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise HomeAssistantError(f"WAC API request failed: {err}") from err
        if not isinstance(data, dict):
            raise HomeAssistantError("WAC API returned an invalid response")
        result = data.get("result")
        if result not in (0, "0", "STRUT_SUCCESS", "SUCCESS"):
            raise HomeAssistantError(f"WAC API action {payload.get('action')} failed: {result if result is not None else 'missing result'}")
        return data

    async def list_fixtures(self) -> list[dict[str, Any]]:
        """List fixture addresses, then read their current details and states."""
        listing = await self.post("/fixture", {"action": 5})
        addresses = listing.get("addr", [])
        if not isinstance(addresses, list):
            raise HomeAssistantError("WAC fixture list did not contain an address list")
        if not addresses:
            return []
        result = await self.post("/fixture", {"action": 3, "addr": addresses})
        fixtures = result.get("fixture", [])
        if not isinstance(fixtures, list):
            raise HomeAssistantError("WAC fixture read did not contain a fixture list")
        return [item for item in fixtures if isinstance(item, dict) and item.get("addr") is not None]

    async def control_fixture(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Send a fixture state update and return the transformer response."""
        return await self.post("/fixture", {"action": 4, "addr": address, "state": state})

    async def read_fixture(self, address: int) -> dict[str, Any]:
        """Read one fixture when a control response omits its resulting state."""
        response = await self.post("/fixture", {"action": 3, "addr": address})
        fixture = response.get("fixture")
        if isinstance(fixture, list):
            for item in fixture:
                if isinstance(item, dict) and int(item.get("addr", -1)) == address:
                    return item
        if response.get("addr") is not None:
            return {
                "addr": response.get("addr"),
                "name": response.get("name"),
                "type": response.get("type"),
                "state": response.get("state"),
                "tune": response.get("tune"),
                "detail": response.get("detail"),
            }
        raise HomeAssistantError(f"WAC API did not return fixture {address}")


class WACDataUpdateCoordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    """Fetch all fixture data from a WAC transformer."""
    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.api = WACApi(async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT])
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=None)

    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        """Fetch fixture list and details."""
        try:
            fixtures = await self.api.list_fixtures()
        except HomeAssistantError as err:
            raise UpdateFailed(str(err)) from err
        result: dict[int, dict[str, Any]] = {}
        for fixture in fixtures:
            try:
                address = int(fixture["addr"])
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Ignoring WAC fixture with invalid address: %s", fixture)
                continue
            result[address] = fixture
        return result

    async def async_control_fixture(self, address: int, state: dict[str, Any]) -> None:
        """Control a fixture and publish its returned state without polling the inventory."""
        try:
            response = await self.api.control_fixture(address, state)
            returned_state = response.get("state")
            if not isinstance(returned_state, dict):
                fixture = await self.api.read_fixture(address)
                returned_state = fixture.get("state")
            if not isinstance(returned_state, dict):
                raise UpdateFailed(f"WAC API did not return state for fixture {address}")
        except HomeAssistantError as err:
            raise UpdateFailed(str(err)) from err

        updated = dict(self.data)
        fixture = dict(updated.get(address, {}))
        fixture["state"] = returned_state
        updated[address] = fixture
        self.async_set_updated_data(updated)

    async def async_control_fixture(self, address: int, state: dict[str, Any]) -> None:
        """Control a fixture and update cached state from the write response."""
        response = await self.api.control_fixture(address, state)
        returned_state = response.get("state")
        if not isinstance(returned_state, dict):
            fixture = await self.api.read_fixture(address)
        else:
            fixture = dict(self.data.get(address, {}))
            fixture["state"] = returned_state

        updated = dict(self.data)
        updated[address] = fixture
        self.async_set_updated_data(updated)
