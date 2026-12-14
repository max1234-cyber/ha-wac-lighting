"""Config flow for WAC Lighting locations and controllers."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_CONTROLLERS,
    CONF_DEVICE_NAME,
    CONF_FIXTURE_POLL_INTERVAL,
    CONF_LOCATION_ID,
    CONF_POLL_AFTER_COMMUNICATION_FAILURE,
    CONF_POLL_DELAY,
    DEFAULT_FIXTURE_POLL_INTERVAL,
    DEFAULT_POLL_DELAY,
    DEFAULT_PORT,
    DOMAIN,
)
from .coordinator import WACApi

_LOGGER = logging.getLogger(__name__)


def _normalise_mac(value: Any) -> str | None:
    """Return a canonical MAC address, or None if invalid."""
    if not isinstance(value, str):
        return None
    compact = re.sub(r"[^0-9A-Fa-f]", "", value)
    if len(compact) != 12:
        return None
    return ":".join(
        compact[index:index + 2] for index in range(0, 12, 2)
    ).upper()


def _normalise_controller_data(
    controllers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return controller records with canonical MAC addresses."""
    return [
        {**controller, "mac": normalized}
        for controller in controllers
        if (normalized := _normalise_mac(controller.get("mac"))) is not None
    ]


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add controllers to a logical WAC location."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Add a controller manually using its network address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            try:
                info = await self._async_read_device_info(host, port)
            except HomeAssistantError as err:
                _LOGGER.warning(
                    "Could not query WAC controller at %s:%s: %s",
                    host, port, err,
                )
                errors["base"] = "cannot_connect"
            else:
                location_id = str(info.get("locationId") or "").strip()
                mac = _normalise_mac(info.get("staMac"))
                if not location_id:
                    errors["base"] = "missing_location_id"
                elif mac is None:
                    errors["base"] = "invalid_mac"
                else:
                    # Manual setup is allowed to recover an ignored discovery.
                    # Look up ignored entries explicitly: the config-flow
                    # unique-ID helper may not return them in every flow context.
                    for entry in self.hass.config_entries.async_entries(
                        DOMAIN, include_ignore=True
                    ):
                        if (
                            entry.source == SOURCE_IGNORE
                            and entry.unique_id == mac
                        ):
                            await self.hass.config_entries.async_remove(
                                entry.entry_id
                            )
                    await self.async_set_unique_id(mac)
                    self._abort_if_unique_id_configured()
                    # A controller can belong to only one logical location.
                    # Config entries are keyed by location ID, so the
                    # controller MAC must be checked across all locations.
                    for entry in self._async_current_entries():
                        if (
                            str(entry.data.get(CONF_LOCATION_ID, "")) != location_id
                            and any(
                                item["mac"] == mac
                                for item in _normalise_controller_data(
                                    entry.data.get(CONF_CONTROLLERS, [])
                                )
                            )
                        ):
                            return self.async_abort(
                                reason="controller_already_configured"
                            )
                    existing_location = next(
                        (
                            entry for entry in self._async_current_entries()
                            if str(entry.data.get(CONF_LOCATION_ID, "")) == location_id
                        ),
                        None,
                    )
                    if existing_location is not None:
                        # A controller added to an existing location inherits
                        # that location's options; do not ask for them again.
                        return await self._async_add_controller(
                            location_id, mac, host, port, info
                        )

                    device_name = str(info.get("deviceName") or "").strip()
                    if not device_name:
                        device_name = f"WAC Controller {mac[-5:].replace(':', '')}"
                    location_name = location_id
                    location_device = dr.async_get(self.hass).async_get_device(
                        {(DOMAIN, f"location_{location_id}")}
                    )
                    if location_device is not None:
                        location_name = (
                            location_device.name_by_user
                            or location_device.name
                            or location_id
                        )
                    self._discovery = {
                        CONF_HOST: host,
                        CONF_PORT: port,
                        "info": info,
                        "location_id": location_id,
                        "mac": mac,
                        "device_name": device_name,
                        "location_name": location_name,
                        "is_new_location": True,
                    }
                    self.async_update_title_placeholders({"name": device_name})
                    return self._async_show_discovery_confirmation()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST): str,
                vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
            }),
            errors=errors,
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> config_entries.ConfigFlowResult:
        """Prepare a meaningful confirmation for a discovered controller."""
        mac = _normalise_mac(discovery_info.properties.get("MAC"))
        if mac is None:
            return self.async_abort(reason="invalid_mac")

        # Check ignored entries explicitly before querying the controller.
        # This also makes the behavior deterministic in all flow contexts.
        if any(
            entry.source == SOURCE_IGNORE and entry.unique_id == mac
            for entry in self.hass.config_entries.async_entries(
                DOMAIN, include_ignore=True
            )
        ):
            return self.async_abort(reason="already_configured")

        # Use controller identity so Home Assistant deduplicates concurrent
        # discovery flows and checks normal configured entries.
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()

        if any(
            _normalise_mac(controller.get("mac")) == mac
            for entry in self._async_current_entries()
            for controller in entry.data.get(CONF_CONTROLLERS, [])
        ):
            return self.async_abort(reason="already_configured")

        host = str(discovery_info.ip_address)
        port = discovery_info.port or DEFAULT_PORT
        try:
            info = await self._async_read_device_info(host, port)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not query discovered WAC controller at %s:%s: %s",
                host, port, err,
            )
            return self.async_abort(reason="cannot_connect")

        location_id = str(info.get("locationId") or "").strip()
        api_mac = _normalise_mac(info.get("staMac"))
        if not location_id:
            return self.async_abort(reason="missing_location_id")
        if api_mac is None:
            return self.async_abort(reason="invalid_mac")
        if api_mac != mac:
            _LOGGER.warning(
                "Discovered WAC controller at %s:%s advertised MAC %s but "
                "/device returned %s", host, port, mac, api_mac,
            )
            return self.async_abort(reason="mac_mismatch")

        device_name = str(info.get("deviceName") or "").strip()
        if not device_name:
            device_name = f"WAC Controller {mac[-5:].replace(':', '')}"

        location_name = location_id
        location_device = dr.async_get(self.hass).async_get_device(
            {(DOMAIN, f"location_{location_id}")}
        )
        if location_device is not None:
            location_name = (
                location_device.name_by_user
                or location_device.name
                or location_id
            )

        self.async_update_title_placeholders({"name": device_name})
        self._discovery = {
            CONF_HOST: host,
            CONF_PORT: port,
            "info": info,
            "location_id": location_id,
            "mac": mac,
            "device_name": device_name,
            "location_name": location_name,
            "is_new_location": not any(
                str(entry.data.get(CONF_LOCATION_ID, "")) == location_id
                for entry in self._async_current_entries()
            ),
        }
        return self._async_show_discovery_confirmation()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Create or update the location after user confirmation."""
        if user_input is None:
            return self._async_show_discovery_confirmation()

        discovery = self._discovery
        return await self._async_add_controller(
            discovery["location_id"],
            discovery["mac"],
            discovery[CONF_HOST],
            discovery[CONF_PORT],
            discovery["info"],
            bool(user_input.get(CONF_POLL_AFTER_COMMUNICATION_FAILURE, False)),
            int(user_input.get(CONF_POLL_DELAY, DEFAULT_POLL_DELAY)),
            int(user_input.get(CONF_FIXTURE_POLL_INTERVAL, DEFAULT_FIXTURE_POLL_INTERVAL)),
        )

    def _async_show_discovery_confirmation(
        self,
    ) -> config_entries.ConfigFlowResult:
        """Show a confirmation-only form with the discovered device details."""
        discovery = self._discovery
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": discovery["device_name"],
                "location": discovery["location_name"],
            },
            data_schema=(vol.Schema({
                vol.Optional(
                    CONF_POLL_AFTER_COMMUNICATION_FAILURE, default=False
                ): bool,
                vol.Optional(
                    CONF_POLL_DELAY, default=DEFAULT_POLL_DELAY
                ): vol.All(int, vol.Range(min=1, max=3600)),
                vol.Optional(
                    CONF_FIXTURE_POLL_INTERVAL, default=DEFAULT_FIXTURE_POLL_INTERVAL
                ): vol.All(int, vol.Range(min=5, max=3600)),
            }) if discovery["is_new_location"] else vol.Schema({})),
        )

    async def _async_read_device_info(
        self, host: str, port: int
    ) -> dict[str, Any]:
        """Query controller metadata during setup or discovery."""
        api = WACApi(async_get_clientsession(self.hass), host, port)
        return await api.read_device_info()

    async def _async_add_controller(
        self,
        location_id: str,
        mac: str,
        host: str,
        port: int,
        info: dict[str, Any],
        poll_after_communication_failure: bool = False,
        poll_delay: int = DEFAULT_POLL_DELAY,
        fixture_poll_interval: int = DEFAULT_FIXTURE_POLL_INTERVAL,
    ) -> config_entries.ConfigFlowResult:
        """Create a location entry or add/update one of its controllers."""
        controller = {
            "mac": mac,
            "host": host,
            "port": port,
        }
        device_name = str(info.get("deviceName") or "").strip()
        if device_name:
            controller[CONF_DEVICE_NAME] = device_name

        for entry in self._async_current_entries():
            controllers = entry.data.get(CONF_CONTROLLERS, [])
            normalized_controllers = _normalise_controller_data(controllers)
            existing = next(
                (item for item in normalized_controllers if item["mac"] == mac),
                None,
            )
            if existing is not None:
                if str(entry.data.get(CONF_LOCATION_ID, "")) != location_id:
                    return self.async_abort(
                        reason="controller_already_configured"
                    )
                updated = [
                    {**item, **controller} if item["mac"] == mac else item
                    for item in normalized_controllers
                ]
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_CONTROLLERS: updated},
                    title=entry.title,
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="controller_updated")

            if str(entry.data.get(CONF_LOCATION_ID, "")) == location_id:
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={
                        **entry.data,
                        CONF_CONTROLLERS: [*normalized_controllers, controller],
                    },
                    title=entry.title,
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="controller_added")

        # The location ID becomes the permanent config-entry identity only
        # after the user has confirmed the discovered controller.
        existing_entry = await self.async_set_unique_id(location_id)
        if existing_entry is not None and existing_entry.source == SOURCE_IGNORE:
            if self.source == SOURCE_USER:
                await self.hass.config_entries.async_remove(existing_entry.entry_id)
            else:
                self._abort_if_unique_id_configured()
        else:
            self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=location_id,
            data={
                CONF_LOCATION_ID: location_id,
                CONF_CONTROLLERS: [controller],
                CONF_POLL_AFTER_COMMUNICATION_FAILURE: poll_after_communication_failure,
                CONF_POLL_DELAY: poll_delay,
                CONF_FIXTURE_POLL_INTERVAL: fixture_poll_interval,
            },
        )
    @staticmethod
    def async_get_options_flow(config_entry):
        """Create the options flow for a WAC location."""
        return WACLightingOptionsFlow()


class WACLightingOptionsFlow(config_entries.OptionsFlow):
    """Manage polling settings for an existing WAC location."""

    async def async_step_init(self, user_input=None):
        """Configure the regular fixture-state polling interval."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_poll_after_failure = self.config_entry.options.get(
            CONF_POLL_AFTER_COMMUNICATION_FAILURE,
            self.config_entry.data.get(
                CONF_POLL_AFTER_COMMUNICATION_FAILURE, False
            ),
        )
        current_poll_delay = self.config_entry.options.get(
            CONF_POLL_DELAY,
            self.config_entry.data.get(CONF_POLL_DELAY, DEFAULT_POLL_DELAY),
        )
        current_interval = self.config_entry.options.get(
            CONF_FIXTURE_POLL_INTERVAL,
            self.config_entry.data.get(
                CONF_FIXTURE_POLL_INTERVAL, DEFAULT_FIXTURE_POLL_INTERVAL
            ),
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_POLL_AFTER_COMMUNICATION_FAILURE,
                    default=current_poll_after_failure,
                ): bool,
                vol.Required(
                    CONF_POLL_DELAY, default=current_poll_delay
                ): vol.All(int, vol.Range(min=1, max=3600)),
                vol.Required(
                    CONF_FIXTURE_POLL_INTERVAL, default=current_interval
                ): vol.All(int, vol.Range(min=5, max=3600)),
            }),
        )

