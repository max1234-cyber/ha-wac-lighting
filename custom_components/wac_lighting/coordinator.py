"""Coordinator and local REST API client for WAC Lighting."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_CONTROLLERS,
    CONF_FIXTURE_POLL_INTERVAL,
    CONF_LOCATION_ID,
    CONF_POLL_AFTER_COMMUNICATION_FAILURE,
    CONF_POLL_DELAY,
    DEFAULT_FIXTURE_POLL_INTERVAL,
    DEFAULT_POLL_DELAY,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
FixtureKey = tuple[str, int]
WAC_ERROR_CODES = {"-6": "SCM communication error (STRUT_SCM_COMM_ERROR)"}


class WACApi:
    """Small client for one WAC controller's local REST API."""

    def __init__(self, session: ClientSession, host: str, port: int) -> None:
        self._session = session
        self._url = f"http://{host}:{port}"
        # Cumulative counters for the current Home Assistant runtime.
        self.request_count = 0
        self.request_successes = 0
        self.request_errors = 0
        self.last_error: str | None = None

    async def post(
        self, path: str, payload: dict[str, Any], *, allow_communication_error: bool = False
    ) -> dict[str, Any]:
        """Send a JSON request to the transformer.

        Command endpoints may return -6 when the SCM communication failed even
        though the controller accepted the request. Preserve that response for
        the coordinator; reads continue to treat it as an error.
        """
        url = f"{self._url}{path}"
        self.request_count += 1
        _LOGGER.debug("WAC API request: POST %s payload=%s", url, payload)
        try:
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
            except TimeoutError as err:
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
                if allow_communication_error and error_code == "-6":
                    self.request_errors += 1
                    self.last_error = description
                    return data
                raise HomeAssistantError(
                    f"WAC API action {payload.get('action')} failed: {description}"
                )
        except HomeAssistantError as err:
            self.request_errors += 1
            self.last_error = str(err)
            raise

        self.request_successes += 1
        self.last_error = None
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
        fixtures = response.get("fixture")
        if isinstance(fixtures, list):
            return [
                item for item in fixtures
                if isinstance(item, dict) and item.get("addr") is not None
            ]
        if len(addresses) == 1 and response.get("addr") is not None:
            return [response]
        raise HomeAssistantError("WAC fixture read did not contain a fixture list")

    async def read_fixture(self, address: int) -> dict[str, Any]:
        """Read one fixture using a one-element address list."""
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
        raw_addresses = response.get("addr", [])
        if not isinstance(raw_addresses, list):
            raise HomeAssistantError("WAC group list did not contain an address list")
        addresses: list[int] = []
        for value in raw_addresses:
            try:
                address = int(value)
            except (TypeError, ValueError):
                continue
            if address != 255:
                addresses.append(address)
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

    async def list_automations(self) -> list[dict[str, Any]]:
        """List automations and read their full definitions."""
        response = await self.post("/automation", {"action": 5})
        raw_addresses = response.get("addr", [])
        if not isinstance(raw_addresses, list):
            raise HomeAssistantError(
                "WAC automation list did not contain an address list"
            )
        addresses: list[int] = []
        for value in raw_addresses:
            try:
                addresses.append(int(value))
            except (TypeError, ValueError):
                _LOGGER.warning("Ignoring invalid WAC automation address %r", value)
        automations: list[dict[str, Any]] = []
        for address in addresses:
            automation = await self.post(
                "/automation", {"action": 3, "addr": address}
            )
            if automation.get("addr") is None:
                automation["addr"] = address
            automations.append(automation)
        return automations

    async def control_automation(self, address: int) -> dict[str, Any]:
        """Activate one WAC automation."""
        return await self.post(
            "/automation", {"action": 4, "addr": address},
            allow_communication_error=True,
        )

    async def control_fixture(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control one fixture."""
        return await self.post(
            "/fixture", {"action": 4, "addr": address, "state": state},
            allow_communication_error=True,
        )

    async def control_group(self, address: int, state: dict[str, Any]) -> dict[str, Any]:
        """Control one WAC group."""
        return await self.post(
            "/group", {"action": 4, "addr": address, "state": state},
            allow_communication_error=True,
        )


class WACDataUpdateCoordinator(DataUpdateCoordinator[dict[FixtureKey, dict[str, Any]]]):
    """Location-wide coordinator aggregating multiple WAC controllers."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.location_id = str(entry.data[CONF_LOCATION_ID])
        self.poll_after_communication_failure = bool(
            entry.options.get(
                CONF_POLL_AFTER_COMMUNICATION_FAILURE,
                entry.data.get(CONF_POLL_AFTER_COMMUNICATION_FAILURE, False),
            )
        )
        self.poll_delay = max(
            1,
            min(
                3600,
                int(entry.options.get(
                    CONF_POLL_DELAY,
                    entry.data.get(CONF_POLL_DELAY, DEFAULT_POLL_DELAY),
                )),
            ),
        )
        self.fixture_poll_interval = max(
            5,
            min(
                3600,
                int(entry.options.get(
                    CONF_FIXTURE_POLL_INTERVAL,
                    entry.data.get(
                        CONF_FIXTURE_POLL_INTERVAL, DEFAULT_FIXTURE_POLL_INTERVAL
                    ),
                )),
            ),
        )
        self.controllers: dict[str, dict[str, Any]] = {
            item["mac"]: dict(item) for item in entry.data[CONF_CONTROLLERS]
        }
        session = async_get_clientsession(hass)
        self.apis: dict[str, WACApi] = {
            mac: WACApi(session, item["host"], int(item["port"]))
            for mac, item in self.controllers.items()
        }
        self.groups: dict[int, dict[str, Any]] = {}
        self.automations: dict[int, dict[str, Any]] = {}
        self.controller_errors: dict[str, str | None] = {
            mac: None for mac in self.controllers
        }
        self.controller_status: dict[str, str] = {
            mac: "unknown" for mac in self.controllers
        }
        self.last_group_command_status: str | None = None
        self.last_group_command_at: datetime | None = None
        self.last_group_command_details: dict[str, Any] = {}
        # Preserve the complete /device response so diagnostics can expose
        # controller-specific fields even when firmware adds new properties.
        self.controller_info: dict[str, dict[str, Any]] = {
            mac: {} for mac in self.controllers
        }
        self._fixture_keys: list[FixtureKey] = []
        self._fixture_versions: dict[FixtureKey, int] = {}
        super().__init__(
            hass, _LOGGER, name=f"{DOMAIN}_{self.location_id}",
            update_interval=timedelta(seconds=self.fixture_poll_interval),
        )

    async def async_refresh_inventory(self) -> None:
        """Refresh the complete fixture and group inventory and their states."""
        new_fixtures: dict[FixtureKey, dict[str, Any]] = {}
        merged_groups: dict[int, dict[str, Any]] = {}
        previous_data = dict(self.data or {})
        previous_groups = self.groups
        previous_automations = self.automations
        merged_automations: dict[int, dict[str, Any]] = {}
        failed_controllers: set[str] = set()

        async def load_controller(mac: str) -> None:
            api = self.apis[mac]
            try:
                device_info = await api.read_device_info()
                self.controller_info[mac] = {
                    key: value for key, value in device_info.items()
                    if key != "result"
                }
            except HomeAssistantError as err:
                # Metadata is diagnostic-only; do not let a failed metadata
                # query prevent otherwise healthy lighting from being loaded.
                _LOGGER.debug(
                    "Could not refresh WAC controller %s metadata: %s", mac, err
                )
            fixture_successes = 0
            fixture_failures = 0
            try:
                addresses, groups = await asyncio.gather(
                    api.list_fixture_addresses(), api.list_groups()
                )
                try:
                    automations = await api.list_automations()
                except HomeAssistantError as err:
                    # Automation support is independent of fixture/group
                    # inventory; keep lighting available if this endpoint fails.
                    _LOGGER.warning(
                        "Could not load WAC automations on controller %s: %s",
                        mac, err,
                    )
                    automations = []
                for automation in automations:
                    try:
                        automation_address = int(automation["addr"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    merged = merged_automations.setdefault(
                        automation_address,
                        {
                            **automation,
                            "addr": automation_address,
                            "controllers": set(),
                            "definitions": {},
                        },
                    )
                    merged["controllers"].add(mac)
                    # Keep each controller's definition: fixture and group
                    # addresses are local to that controller, even when an
                    # automation address is shared by a WAC location.
                    merged.setdefault("definitions", {})[mac] = dict(automation)
                    merged.update({
                        key: value for key, value in automation.items()
                        if key not in {"controllers", "definitions"}
                    })
                for address in addresses:
                    key = (mac, address)
                    # Invalidate any older state poll for this fixture. A
                    # control issued after this point increments the version
                    # again and takes precedence over this inventory response.
                    version = self._fixture_versions.get(key, 0) + 1
                    self._fixture_versions[key] = version
                    try:
                        fixture = await api.read_fixture(address)
                    except HomeAssistantError as err:
                        fixture_failures += 1
                        _LOGGER.warning(
                            "Could not read WAC fixture %s on controller %s: %s",
                            address, mac, err,
                        )
                        previous = (self.data or {}).get(
                            (mac, address), previous_data.get((mac, address))
                        )
                        if previous is not None:
                            new_fixtures[(mac, address)] = previous
                        continue
                    try:
                        fixture_address = int(fixture["addr"])
                    except (KeyError, TypeError, ValueError):
                        previous = (self.data or {}).get(
                            key, previous_data.get(key)
                        )
                        if previous is not None:
                            new_fixtures[key] = previous
                        continue
                    fixture_key = (mac, fixture_address)
                    # A user control issued during this inventory scan wins
                    # over the older state response returned by the scan.
                    if self._fixture_versions.get(fixture_key, 0) != version:
                        fixture = (self.data or {}).get(
                            fixture_key, previous_data.get(fixture_key, fixture)
                        )
                    fixture["controller_mac"] = mac
                    new_fixtures[fixture_key] = fixture
                    fixture_successes += 1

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
                self.controller_errors[mac] = (
                    f"{fixture_failures} fixture read(s) failed"
                    if fixture_failures else None
                )
                self.controller_status[mac] = (
                    "offline" if fixture_failures and not fixture_successes
                    else "partial" if fixture_failures else "online"
                )
            except HomeAssistantError as err:
                failed_controllers.add(mac)
                self.controller_errors[mac] = str(err)
                self.controller_status[mac] = "offline"
                _LOGGER.warning(
                    "Could not load WAC controller %s inventory: %s", mac, err
                )
                for key, fixture in previous_data.items():
                    if key[0] == mac:
                        new_fixtures[key] = fixture

        await asyncio.gather(*(load_controller(mac) for mac in self.controllers))

        # Preserve last-known group membership for controllers whose inventory
        # could not be read. Successful controllers still contribute their
        # freshly queried memberships to the same location-wide groups.
        for address, previous in previous_groups.items():
            failed_members = [
                key for key in previous.get("members", [])
                if key[0] in failed_controllers
            ]
            if not failed_members:
                continue
            merged = merged_groups.setdefault(
                address,
                {
                    "addr": address,
                    "name": previous.get("name") or f"Lighting group {address}",
                    "members": [],
                    "controllers": set(),
                },
            )
            merged["members"].extend(failed_members)
            merged["controllers"].update(key[0] for key in failed_members)

        for group in merged_groups.values():
            group["members"] = list(dict.fromkeys(group["members"]))
        for address, previous in previous_automations.items():
            if any(mac in failed_controllers for mac in previous.get("controllers", set())):
                merged = merged_automations.setdefault(address, previous)
                merged["controllers"].update(
                    mac for mac in previous.get("controllers", set())
                    if mac in failed_controllers
                )
                merged.setdefault("definitions", {}).update({
                    mac: definition
                    for mac, definition in previous.get("definitions", {}).items()
                    if mac in failed_controllers
                })
        self.groups = merged_groups
        self.automations = merged_automations
        self._fixture_keys = list(new_fixtures)
        self._fixture_versions = {
            key: self._fixture_versions.get(key, 0) for key in self._fixture_keys
        }
        self.async_set_updated_data(new_fixtures)

    async def async_refresh_controller(self, mac: str) -> None:
        """Refresh one controller's diagnostics and all of its fixture states."""
        if mac not in self.apis:
            raise HomeAssistantError(f"Unknown WAC controller {mac}")

        api = self.apis[mac]
        try:
            device_info = await api.read_device_info()
            self.controller_info[mac] = {
                key: value for key, value in device_info.items()
                if key != "result"
            }
            addresses = await api.list_fixture_addresses()
            updated = dict(self.data or {})
            refreshed_keys: list[FixtureKey] = []
            for address in addresses:
                key = (mac, address)
                version = self._fixture_versions.get(key, 0) + 1
                self._fixture_versions[key] = version
                try:
                    fixture = await api.read_fixture(address)
                except HomeAssistantError as err:
                    _LOGGER.warning(
                        "Could not refresh WAC fixture %s on controller %s: %s",
                        address, mac, err,
                    )
                    previous = updated.get(key)
                    if previous is not None:
                        refreshed_keys.append(key)
                    continue
                try:
                    fixture_address = int(fixture["addr"])
                except (KeyError, TypeError, ValueError):
                    continue
                fixture_key = (mac, fixture_address)
                if self._fixture_versions.get(fixture_key) != version:
                    continue
                fixture["controller_mac"] = mac
                updated[fixture_key] = {
                    **updated.get(fixture_key, {}),
                    **fixture,
                }
                refreshed_keys.append(fixture_key)

            # Replace this controller's inventory while retaining other
            # controllers' entities and their last-known state.
            for key in [key for key in self._fixture_keys if key[0] == mac]:
                if key not in refreshed_keys:
                    self._fixture_versions[key] = self._fixture_versions.get(key, 0) + 1
                    updated.pop(key, None)
            self._fixture_keys = [
                key for key in self._fixture_keys if key[0] != mac
            ] + refreshed_keys
            self.controller_errors[mac] = None
            self.async_set_updated_data(updated)
        except HomeAssistantError as err:
            self.controller_errors[mac] = str(err)
            self.async_set_updated_data(dict(self.data or {}))
            raise

    async def _async_update_data(self) -> dict[FixtureKey, dict[str, Any]]:
        """Poll each known fixture individually without rescanning topology."""
        poll_results: dict[FixtureKey, dict[str, Any]] = {}
        poll_versions: dict[FixtureKey, int] = {}

        cycle_results: dict[str, dict[str, Any]] = {
            mac: {"successes": 0, "failures": []} for mac in self.controllers
        }
        for key in self._fixture_keys:
            mac, address = key
            version = self._fixture_versions.get(key, 0)
            try:
                fixture = await self.apis[mac].read_fixture(address)
            except HomeAssistantError as err:
                cycle_results[mac]["failures"].append(f"Fixture {address}: {err}")
                _LOGGER.debug(
                    "WAC state poll failed for fixture %s on %s: %s",
                    address, mac, err,
                )
                continue
            if (
                key in self._fixture_keys
                and self._fixture_versions.get(key, 0) == version
            ):
                fixture["controller_mac"] = mac
                poll_results[key] = fixture
                poll_versions[key] = version
                cycle_results[mac]["successes"] += 1

        for mac, result in cycle_results.items():
            successes = result["successes"]
            failures = result["failures"]
            if failures and not successes:
                self.controller_status[mac] = "offline"
                self.controller_errors[mac] = "; ".join(failures)
            elif failures:
                self.controller_status[mac] = "partial"
                self.controller_errors[mac] = "; ".join(failures)
            elif successes or not any(key[0] == mac for key in self._fixture_keys):
                self.controller_status[mac] = "online"
                self.controller_errors[mac] = None

        updated = dict(self.data or {})
        for key, fixture in poll_results.items():
            if self._fixture_versions.get(key, 0) == poll_versions[key]:
                updated[key] = {**updated.get(key, {}), **fixture}
        return updated

    def _async_apply_optimistic_states(
        self, states: dict[FixtureKey, dict[str, Any]]
    ) -> None:
        """Publish requested fixture states immediately, before controller I/O."""
        if not states:
            return
        updated = dict(self.data or {})
        changed = False
        for key, state in states.items():
            if key not in updated:
                continue
            current = dict(updated[key])
            current_state = dict(current.get("state") or {})
            current_state.update(state)
            current["state"] = current_state
            updated[key] = current
            changed = True
        if changed:
            self.async_set_updated_data(updated)

    def _schedule_fixture_refresh(
        self, keys: set[FixtureKey], reason: str
    ) -> None:
        """Refresh affected fixtures once after a configured communication failure."""
        if not self.poll_after_communication_failure:
            return
        versions = {
            key: self._fixture_versions.get(key, 0)
            for key in keys
            if key in self._fixture_keys
        }
        if not versions:
            return

        async def refresh_after_delay() -> None:
            await asyncio.sleep(self.poll_delay)
            updated = dict(self.data or {})
            changed = False
            for key, version in versions.items():
                if (
                    key not in self._fixture_keys
                    or self._fixture_versions.get(key, 0) != version
                ):
                    continue
                mac, fixture_address = key
                try:
                    fixture = await self.apis[mac].read_fixture(fixture_address)
                except HomeAssistantError as err:
                    _LOGGER.warning(
                        "Could not refresh WAC fixture %s on %s after %s: %s",
                        fixture_address, mac, reason, err,
                    )
                    continue
                if (
                    key not in self._fixture_keys
                    or self._fixture_versions.get(key, 0) != version
                ):
                    continue
                try:
                    returned_address = int(fixture["addr"])
                except (KeyError, TypeError, ValueError):
                    _LOGGER.warning(
                        "Ignoring invalid WAC fixture response for %s on %s",
                        fixture_address, mac,
                    )
                    continue
                if returned_address != fixture_address:
                    _LOGGER.warning(
                        "Ignoring mismatched WAC fixture response: requested %s "
                        "on %s but received %s",
                        fixture_address, mac, returned_address,
                    )
                    continue
                current = dict(updated.get(key, {}))
                current.update(fixture)
                current["controller_mac"] = mac
                updated[key] = current
                changed = True
            if changed:
                self.async_set_updated_data(updated)

        self.hass.async_create_task(refresh_after_delay())

    async def async_control_fixture(
        self, mac: str, address: int, state: dict[str, Any]
    ) -> None:
        """Wait for the controller response, then publish the requested state."""
        key = (mac, address)
        version = self._fixture_versions.get(key, 0) + 1
        self._fixture_versions[key] = version
        try:
            response = await self.apis[mac].control_fixture(address, state)
        except HomeAssistantError as err:
            self.controller_errors[mac] = str(err)
            _LOGGER.warning("WAC fixture control %s on %s failed: %s", address, mac, err)
            raise
        if self._fixture_versions.get(key, 0) != version:
            return
        self._async_apply_optimistic_states({key: state})
        if str(response.get("result")) == "-6":
            self.controller_errors[mac] = self.apis[mac].last_error
            self._schedule_fixture_refresh({key}, f"fixture control {address}")
        else:
            self.controller_errors[mac] = None

    async def async_activate_automation(self, address: int) -> None:
        """Activate the automation and wait for each participating controller."""
        automation = self.automations.get(address)
        if automation is None:
            raise HomeAssistantError(f"Unknown WAC automation {address}")
        controllers = sorted(automation.get("controllers", set()))
        if not controllers:
            raise HomeAssistantError(f"WAC automation {address} has no available controller")

        definitions = automation.get("definitions", {})
        desired_by_controller: dict[str, dict[FixtureKey, dict[str, Any]]] = {}
        dynamic_by_controller: dict[str, set[FixtureKey]] = {}
        versions_by_controller: dict[str, dict[FixtureKey, int]] = {}
        for mac in controllers:
            definition = definitions.get(mac, automation)
            try:
                automation_type = int(definition.get("type", 1))
            except (TypeError, ValueError):
                automation_type = 1
            desired: dict[FixtureKey, dict[str, Any]] = {}
            dynamic: set[FixtureKey] = set()
            if automation_type != 1:
                dynamic.update(key for key in self._fixture_keys if key[0] == mac)
            else:
                fixed_actions = False
                groups = definition.get("group", [])
                if isinstance(groups, list):
                    for item in groups:
                        if not isinstance(item, dict) or not isinstance(item.get("state"), dict):
                            continue
                        try:
                            group_address = int(item["addr"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        group = self.groups.get(group_address)
                        members = [key for key in (group or {}).get("members", []) if key[0] == mac]
                        if not members:
                            dynamic.update(key for key in self._fixture_keys if key[0] == mac)
                            continue
                        for key in members:
                            desired.setdefault(key, {}).update(item["state"])
                        fixed_actions = True
                fixtures = definition.get("fixture", [])
                if isinstance(fixtures, list):
                    for item in fixtures:
                        if not isinstance(item, dict) or not isinstance(item.get("state"), dict):
                            continue
                        try:
                            key = (mac, int(item["addr"]))
                        except (KeyError, TypeError, ValueError):
                            continue
                        desired.setdefault(key, {}).update(item["state"])
                        fixed_actions = True
                if not fixed_actions and not dynamic:
                    dynamic.update(key for key in self._fixture_keys if key[0] == mac)
            desired_by_controller[mac] = desired
            dynamic_by_controller[mac] = dynamic
            versions_by_controller[mac] = {}
            for key in set(desired) | dynamic:
                version = self._fixture_versions.get(key, 0) + 1
                self._fixture_versions[key] = version
                versions_by_controller[mac][key] = version

        async def activate(mac: str):
            try:
                return mac, await self.apis[mac].control_automation(address), None
            except HomeAssistantError as err:
                return mac, None, err

        results = await asyncio.gather(*(activate(mac) for mac in controllers))
        for mac, response, error in results:
            versions = versions_by_controller[mac]
            current_keys = {
                key for key, version in versions.items()
                if self._fixture_versions.get(key, 0) == version
            }
            if error is not None:
                self.controller_errors[mac] = str(error)
                _LOGGER.warning("WAC automation %s on %s failed: %s", address, mac, error)
                continue
            assert response is not None
            self._async_apply_optimistic_states({
                key: state for key, state in desired_by_controller[mac].items()
                if key in current_keys
            })
            if str(response.get("result")) == "-6":
                self.controller_errors[mac] = self.apis[mac].last_error
                self._schedule_fixture_refresh(current_keys, f"automation {address}")
            else:
                self.controller_errors[mac] = None

    async def async_control_group(self, address: int, state: dict[str, Any]) -> None:
        """Wait for each controller's group response and update successful members."""
        group = self.groups.get(address)
        if group is None:
            raise HomeAssistantError(f"Unknown WAC group {address}")
        members: list[FixtureKey] = list(group["members"])
        controllers = sorted(group["controllers"])
        versions: dict[FixtureKey, int] = {}
        for key in members:
            version = self._fixture_versions.get(key, 0) + 1
            self._fixture_versions[key] = version
            versions[key] = version

        async def control(mac: str):
            try:
                return mac, await self.apis[mac].control_group(address, state), None
            except HomeAssistantError as err:
                return mac, None, err

        results = await asyncio.gather(*(control(mac) for mac in controllers))
        successful_states: dict[FixtureKey, dict[str, Any]] = {}
        succeeded: list[str] = []
        failed: dict[str, str] = {}
        for mac, response, error in results:
            controller_members = [
                key for key in members
                if key[0] == mac and self._fixture_versions.get(key, 0) == versions[key]
            ]
            if error is not None:
                self.controller_errors[mac] = str(error)
                failed[mac] = str(error)
                _LOGGER.warning("WAC group control %s on %s failed: %s", address, mac, error)
                continue
            assert response is not None
            successful_states.update({
                key: state for key in controller_members
            })
            if str(response.get("result")) == "-6":
                message = self.apis[mac].last_error or "SCM communication error"
                self.controller_errors[mac] = message
                failed[mac] = message
                self._schedule_fixture_refresh(
                    set(controller_members), f"group control {address}"
                )
            else:
                self.controller_errors[mac] = None
                succeeded.append(mac)
        self._async_apply_optimistic_states(successful_states)
        self.last_group_command_at = datetime.now(timezone.utc)
        self.last_group_command_status = (
            "failed" if not succeeded else "partial" if failed else "success"
        )
        self.last_group_command_details = {
            "group_address": address,
            "controllers_succeeded": succeeded,
            "controllers_failed": failed,
        }
        # Publish once more so location diagnostic sensors see the new result
        # after optimistic fixture state has been applied.
        self.async_set_updated_data(dict(self.data or {}))
