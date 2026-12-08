"""Coordinator and local REST API client for WAC Lighting."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

WAC_ERROR_CODES = {"-6": "SCM communication error (STRUT_SCM_COMM_ERROR)"}


class WACApi:
    """Small client for the WAC local REST API."""

    def __init__(self, session: ClientSession, host: str, port: int) -> None:
        self._session = session
        self._url = f"http://{host}:{port}"
        self._request_lock = asyncio.Lock()

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON request to the transformer."""
        url = f"{self._url}{path}"
        _LOGGER.debug("WAC API request: POST %s payload=%s", url, payload)
        try:
            # One REST connection fronts a shared SCM/fixture bus. Serialize
            # every operation, including polling and control requests, so a
            # state read cannot overlap a write or another inventory read.
            async with self._request_lock:
                async with self._session.post(
                    url, json=payload, timeout=ClientTimeout(total=10)
                ) as response:
                    if response.status >= 400:
                        body = await response.text()
                        _LOGGER.error(
                            "WAC API HTTP error: POST %s returned HTTP %s; body=%s",
                            url,
                            response.status,
                            body,
                        )
                        response.raise_for_status()
                    data = await response.json(content_type=None)
                    _LOGGER.debug(
                        "WAC API response: POST %s HTTP %s body=%s",
                        url,
                        response.status,
                        data,
                    )
        except TimeoutError as err:
            _LOGGER.error("WAC API request timed out: POST %s: %s", url, err)
            raise HomeAssistantError("WAC API request timed out") from err
        except ClientError as err:
            _LOGGER.error("WAC API connection/HTTP error: POST %s: %s", url, err)
            raise HomeAssistantError(f"WAC API request failed: {err}") from err
        except ValueError as err:
            _LOGGER.error("WAC API returned invalid JSON: POST %s: %s", url, err)
            raise HomeAssistantError(f"WAC API returned invalid JSON: {err}") from err

        if not isinstance(data, dict):
            raise HomeAssistantError("WAC API returned an invalid response")
        result = data.get("result")
        if result not in (0, "0", "STRUT_SUCCESS", "SUCCESS"):
            error_code = str(result) if result is not None else None
            description = WAC_ERROR_CODES.get(error_code, error_code or "missing result")
            _LOGGER.error(
                "WAC API action %s failed: POST %s result=%s response=%s",
                payload.get("action"),
                url,
                result,
                data,
            )
            raise HomeAssistantError(
                f"WAC API action {payload.get('action')} failed: {description}"
            )
        return data

    async def read_device_info(self) -> dict[str, Any]:
        """Read controller metadata."""
        return await self.post("/device", {"query": True})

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
        return [
            item
            for item in fixtures
            if isinstance(item, dict) and item.get("addr") is not None
        ]

    async def control_fixture(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control a single fixture."""
        return await self.post("/fixture", {"action": 4, "addr": address, "state": state})

    async def list_groups(self) -> list[dict[str, Any]]:
        """List user-created groups and read their membership."""
        listing = await self.post("/group", {"action": 5})
        addresses = listing.get("addr", [])
        if not isinstance(addresses, list):
            raise HomeAssistantError("WAC group list did not contain an address list")
        addresses = [address for address in addresses if address != 255]
        if not addresses:
            return []
        response = await self.post("/group", {"action": 3, "addr": addresses})
        groups = response.get("group")
        if isinstance(groups, list):
            return [
                item
                for item in groups
                if isinstance(item, dict) and item.get("addr") is not None
            ]
        if response.get("addr") is not None:
            return [
                {
                    "addr": response["addr"],
                    "name": response.get("name"),
                    "fixture": response.get("fixture", []),
                }
            ]
        raise HomeAssistantError("WAC group read did not contain group details")

    async def control_group(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control all fixtures in one controller-local group."""
        return await self.post("/group", {"action": 4, "addr": address, "state": state})

    async def read_fixtures(self, addresses: list[int]) -> list[dict[str, Any]]:
        """Read multiple fixture states."""
        if not addresses:
            return []
        response = await self.post("/fixture", {"action": 3, "addr": addresses})
        fixtures = response.get("fixture", [])
        if not isinstance(fixtures, list):
            raise HomeAssistantError("WAC fixture read did not contain a fixture list")
        return [
            item
            for item in fixtures
            if isinstance(item, dict) and item.get("addr") is not None
        ]

    async def read_fixture(self, address: int) -> dict[str, Any]:
        """Read one fixture after a control response omits resulting state."""
        response = await self.post("/fixture", {"action": 3, "addr": address})
        fixtures = response.get("fixture")
        if isinstance(fixtures, list):
            for item in fixtures:
                if isinstance(item, dict) and int(item.get("addr", -1)) == address:
                    return item
        if response.get("addr") is not None:
            return {
                key: response.get(key)
                for key in ("addr", "name", "type", "state", "tune", "detail")
            }
        raise HomeAssistantError(f"WAC API did not return fixture {address}")


class WACDataUpdateCoordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    """Independently poll one physical WAC controller."""

    def __init__(self, hass: HomeAssistant, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.api = WACApi(async_get_clientsession(hass), host, port)
        self.groups: dict[int, dict[str, Any]] = {}
        self.device_info: dict[str, Any] = {}
        # All operations on one controller share an SCM bus. Serialize polling
        # and control commands so independent entities cannot contend for it.
        self._api_lock = asyncio.Lock()
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{host}",
            update_interval=timedelta(seconds=60),
        )

    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        """Fetch fixtures and groups for this controller only."""
        try:
            # Serialize requests to one controller. The local API bridges to
            # a shared SCM/fixture bus, so concurrent inventory operations can
            # contend with each other and surface transient SCM communication errors.
            async with self._api_lock:
                fixtures = await self.api.list_fixtures()
                groups = await self.api.list_groups()
        except HomeAssistantError as err:
            raise UpdateFailed(str(err)) from err
        self.groups = {}
        for group in groups:
            try:
                address = int(group["addr"])
                members = group.get("fixture", [])
                if address == 255 or not isinstance(members, list):
                    continue
                group["fixture"] = [int(member) for member in members]
                self.groups[address] = group
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Ignoring WAC group with invalid address or membership: %s", group)
        result: dict[int, dict[str, Any]] = {}
        for fixture in fixtures:
            try:
                result[int(fixture["addr"])] = fixture
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Ignoring WAC fixture with invalid address: %s", fixture)
        return result

    async def async_control_group(self, address: int, state: dict[str, Any]) -> None:
        """Control a native group and refresh its member fixture states."""
        async with self._api_lock:
            await self.api.control_group(address, state)
            fixtures = await self.api.read_fixtures(
                self.groups.get(address, {}).get("fixture", [])
            )
        updated = dict(self.data or {})
        for fixture in fixtures:
            try:
                updated[int(fixture["addr"])] = fixture
            except (KeyError, TypeError, ValueError):
                continue
        self.async_set_updated_data(updated)

    async def async_control_fixture(self, address: int, state: dict[str, Any]) -> None:
        """Control one fixture and publish its resulting state."""
        async with self._api_lock:
            response = await self.api.control_fixture(address, state)
            returned_state = response.get("state")
            if not isinstance(returned_state, dict):
                fixture = await self.api.read_fixture(address)
                returned_state = fixture.get("state")
        if not isinstance(returned_state, dict):
            raise HomeAssistantError(f"WAC API did not return state for fixture {address}")
        updated = dict(self.data or {})
        current = dict(updated.get(address, {}))
        current["state"] = returned_state
        updated[address] = current
        self.async_set_updated_data(updated)
