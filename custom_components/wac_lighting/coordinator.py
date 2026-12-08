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

from .const import CONF_CONTROLLERS, CONF_LOCATION_ID, DOMAIN

_LOGGER = logging.getLogger(__name__)
FixtureKey = tuple[str, int]

WAC_ERROR_CODES = {"-6": "SCM communication error (STRUT_SCM_COMM_ERROR)"}


class WACApi:
    """Small client for one WAC controller's local REST API."""

    def __init__(self, session: ClientSession, host: str, port: int) -> None:
        self._session = session
        self._url = f"http://{host}:{port}"

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON request to the transformer."""
        url = f"{self._url}{path}"
        _LOGGER.debug("WAC API request: POST %s payload=%s", url, payload)
        try:
            async with self._session.post(
                url, json=payload, timeout=ClientTimeout(total=10)
            ) as response:
                if response.status >= 400:
                    body = await response.text()
                    _LOGGER.error(
                        "WAC API HTTP error: POST %s returned HTTP %s; body=%s",
                        url, response.status, body,
                    )
                    response.raise_for_status()
                data = await response.json(content_type=None)
                _LOGGER.debug(
                    "WAC API response: POST %s HTTP %s body=%s",
                    url, response.status, data,
                )
        except asyncio.TimeoutError as err:
            raise HomeAssistantError("WAC API request timed out") from err
        except ClientError as err:
            raise HomeAssistantError(f"WAC API request failed: {err}") from err
        except ValueError as err:
            raise HomeAssistantError(f"WAC API returned invalid JSON: {err}") from err

        if not isinstance(data, dict):
            raise HomeAssistantError("WAC API returned an invalid response")
        result = data.get("result")
        if result not in (0, "0", "STRUT_SUCCESS", "SUCCESS"):
            error_code = str(result) if result is not None else None
            description = WAC_ERROR_CODES.get(error_code, error_code or "missing result")
            raise HomeAssistantError(
                f"WAC API action {payload.get('action')} failed: {description}"
            )
        return data

    async def read_device_info(self) -> dict[str, Any]:
        """Read controller metadata, including its location identifier."""
        return await self.post("/device", {"query": True})

    async def list_fixture_addresses(self) -> list[int]:
        """Read the controller's fixture address inventory."""
        response = await self.post("/fixture", {"action": 5})
        addresses = response.get("addr", [])
        if not isinstance(addresses, list):
            raise HomeAssistantError("WAC fixture list did not contain an address list")
        result: list[int] = []
        for address in addresses:
            try:
                result.append(int(address))
            except (TypeError, ValueError):
                _LOGGER.warning("Ignoring invalid WAC fixture address %r", address)
        return result

    async def read_fixtures(self, addresses: list[int]) -> list[dict[str, Any]]:
        """Read fixture details and states for the supplied address list."""
        if not addresses:
            return []
        response = await self.post("/fixture", {"action": 3, "addr": addresses})
        fixtures = response.get("fixture", [])
        if isinstance(fixtures, list):
            return [
                item for item in fixtures
                if isinstance(item, dict) and item.get("addr") is not None
            ]
        # Some firmware returns the one-item result at the top level.
        if len(addresses) == 1 and response.get("addr") is not None:
            return [response]
        raise HomeAssistantError("WAC fixture read did not contain a fixture list")

    async def read_fixture(self, address: int) -> dict[str, Any]:
        """Read one fixture using the normal list payload with exactly one address."""
        fixtures = await self.read_fixtures([address])
        for fixture in fixtures:
            try:
                if int(fixture["addr"]) == address:
                    return fixture
            except (KeyError, TypeError, ValueError):
                continue
        raise HomeAssistantError(f"WAC API did not return fixture {address}")

    async def list_groups(self) -> list[dict[str, Any]]:
        """Read user-created group definitions and local fixture membership."""
        response = await self.post("/group", {"action": 5})
        addresses = response.get("addr", [])
        if not isinstance(addresses, list):
            raise HomeAssistantError("WAC group list did not contain an address list")
        addresses = [int(address) for address in addresses if str(address) != "255"]
        if not addresses:
            return []
        response = await self.post("/group", {"action": 3, "addr": addresses})
        groups = response.get("group")
        if isinstance(groups, list):
            return [
                item for item in groups
                if isinstance(item, dict) and item.get("addr") is not None
            ]
        if response.get("addr") is not None:
            return [{
                "addr": response["addr"],
                "name": response.get("name"),
                "fixture": response.get("fixture", []),
            }]
        raise HomeAssistantError("WAC group read did not contain group details")

    async def control_fixture(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control one fixture."""
        return await self.post(
            "/fixture", {"action": 4, "addr": address, "state": state}
        )

    async def control_group(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control one WAC group."""
        return await self.post(
            "/group", {"action": 4, "addr": address, "state": state}
        )


class WACDataUpdateCoordinator(DataUpdateCoordinator[dict[FixtureKey, dict[str, Any]]]):
    """Location-wide coordinator aggregating multiple WAC controllers."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.location_id = str(entry.data[CONF_LOCATION_ID])
        self.controllers: dict[str, dict[str, Any]] = {
            item["mac"]: dict(item) for item in entry.data[CONF_CONTROLLERS]
        }
        session = async_get_clientsession(hass)
        self.apis: dict[str, WACApi] = {
            mac: WACApi(session, item["host"], int(item["port"]))
            for mac, item in self.controllers.items()
        }
        self.groups: dict[int, dict[str, Any]] = {}
        self.controller_errors: dict[str, str | None] = {
            mac: None for mac in self.controllers
        }
        self._fixture_keys: list[FixtureKey] = []
        self._poll_lock = asyncio.Lock()
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.location_id}",
            update_interval=timedelta(seconds=60),
        )

    async def async_refresh_inventory(self) -> None:
        """Refresh fixture and group topology; called only at setup/reload."""
        new_fixtures: dict[FixtureKey, dict[str, Any]] = {}
        merged_groups: dict[int, dict[str, Any]] = {}

        async def load_controller(mac: str) -> None:
            api = self.apis[mac]
            try:
                addresses, groups = await asyncio.gather(
                    api.list_fixture_addresses(), api.list_groups()
                )
                fixtures = []
                # Deliberately query one fixture at a time. The controller's
                # bulk state request can occupy its API for several seconds.
                for address in addresses:
                    try:
                        fixtures.append(await api.read_fixture(address))
                    except HomeAssistantError as err:
                        _LOGGER.warning(
                            "Could not read WAC fixture %s on controller %s: %s",
                            address, mac, err,
                        )
                for fixture in fixtures:
                    try:
                        address = int(fixture["addr"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    fixture["controller_mac"] = mac
                    new_fixtures[(mac, address)] = fixture

                for group in groups:
                    try:
                        group_address = int(group["addr"])
                        members = group.get("fixture", [])
                        if group_address == 255 or not isinstance(members, list):
                            continue
                        normalized_members = []
                        for member in members:
                            try:
                                normalized_members.append((mac, int(member)))
                            except (TypeError, ValueError):
                                continue
                    except (KeyError, TypeError, ValueError):
                        continue
                    merged = merged_groups.setdefault(
                        group_address,
                        {
                            "addr": group_address,
                            "name": group.get("name") or f"Lighting group {group_address}",
                            "members": [],
                            "controllers": set(),
                        },
                    )
                    if group.get("name"):
                        merged["name"] = str(group["name"])
                    merged["members"].extend(normalized_members)
                    merged["controllers"].add(mac)
                self.controller_errors[mac] = None
            except HomeAssistantError as err:
                self.controller_errors[mac] = str(err)
                _LOGGER.warning("Could not load WAC controller %s inventory: %s", mac, err)

        await asyncio.gather(*(load_controller(mac) for mac in self.controllers))
        for group in merged_groups.values():
            group["members"] = list(dict.fromkeys(group["members"]))
        self.groups = merged_groups
        self._fixture_keys = list(new_fixtures)
        self.async_set_updated_data(new_fixtures)

    async def _async_update_data(self) -> dict[FixtureKey, dict[str, Any]]:
        """Poll each known fixture individually; never rescan topology here."""
        # Do not hold a global API lock: a user command can be sent while a
        # state request is in flight. Each request contains only one fixture.
        updated = dict(self.data or {})
        if not self._fixture_keys:
            return updated

        async def poll_fixture(key: FixtureKey) -> None:
            mac, address = key
            try:
                fixture = await self.apis[mac].read_fixture(address)
            except HomeAssistantError as err:
                self.controller_errors[mac] = str(err)
                _LOGGER.debug(
                    "WAC state poll failed for fixture %s on %s: %s",
                    address, mac, err,
                )
                return
            fixture["controller_mac"] = mac
            updated[key] = fixture
            self.controller_errors[mac] = None

        # Sequential polling keeps load on each controller modest. Control
        # requests remain concurrent and are not serialized behind this loop.
        for key in self._fixture_keys:
            await poll_fixture(key)
        return updated

    async def async_control_fixture(
        self, mac: str, address: int, state: dict[str, Any]
    ) -> None:
        """Control one fixture and publish its resulting state."""
        response = await self.apis[mac].control_fixture(address, state)
        returned_state = response.get("state")
        if not isinstance(returned_state, dict):
            fixture = await self.apis[mac].read_fixture(address)
            returned_state = fixture.get("state")
        if not isinstance(returned_state, dict):
            raise HomeAssistantError(f"WAC API did not return state for fixture {address}")
        key = (mac, address)
        updated = dict(self.data or {})
        current = dict(updated.get(key, {}))
        current["controller_mac"] = mac
        current["state"] = returned_state
        updated[key] = current
        self.async_set_updated_data(updated)

    async def async_control_group(self, address: int, state: dict[str, Any]) -> None:
        """Control a location-wide group on every controller exposing that group."""
        group = self.groups.get(address)
        if group is None:
            raise HomeAssistantError(f"Unknown WAC group {address}")
        controllers = sorted(group["controllers"])
        # A location-wide group may be represented by a local group on several
        # controllers. Send the command to each representation concurrently.
        await asyncio.gather(*(
            self.apis[mac].control_group(address, state) for mac in controllers
        ))
        # Optimistically update member state instead of issuing a long sequence
        # of follow-up reads after the group command.
        updated = dict(self.data or {})
        for key in group["members"]:
            current = dict(updated.get(key, {}))
            current_state = dict(current.get("state") or {})
            current_state.update(state)
            current["state"] = current_state
            updated[key] = current
        self.async_set_updated_data(updated)
