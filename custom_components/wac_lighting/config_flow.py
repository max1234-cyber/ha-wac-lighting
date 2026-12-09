"""Config flow for WAC Lighting locations and controllers."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_CONTROLLERS,
    CONF_DEVICE_NAME,
    CONF_LOCATION_ID,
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


def _mac_suffix_from_zeroconf_name(name: str) -> str | None:
    """Extract the final three MAC octets from a WAC mDNS instance name."""
    instance_name = name.split(".", 1)[0]
    match = re.search(
        r"(?:^|_)([0-9A-Fa-f]{2})_([0-9A-Fa-f]{2})_([0-9A-Fa-f]{2})$",
        instance_name,
    )
    if match is None:
        return None
    return "".join(part.upper() for part in match.groups())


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
                    return await self._async_add_controller(
                        location_id, mac, host, port, info
                    )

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
        # The mDNS instance name includes the controller's final three MAC
        # octets (WAC_CS_XX_XX_XX). Suppress rediscovery before making an
        # HTTP request to a controller that is already configured.
        discovered_mac_suffix = _mac_suffix_from_zeroconf_name(
            discovery_info.name
        )
        if discovered_mac_suffix and any(
            (stored_mac := _normalise_mac(controller.get("mac")))
            and stored_mac.replace(":", "").endswith(discovered_mac_suffix)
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
        mac = _normalise_mac(info.get("staMac"))
        if not location_id:
            return self.async_abort(reason="missing_location_id")
        if mac is None:
            return self.async_abort(reason="invalid_mac")

        device_name = str(info.get("deviceName") or "").strip()
        if not device_name:
            device_name = f"WAC Controller {mac[-5:].replace(':', '')}"

        # If this location already exists, use its user-assigned device name
        # in the confirmation text; otherwise use the controller's location ID.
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
        )

    async def _async_read_device_info(
        self, host: str, port: int
    ) -> dict[str, Any]:
        """Query the controller metadata endpoint after user initiation."""
        api = WACApi(async_get_clientsession(self.hass), host, port)
        return await api.read_device_info()

    async def _async_add_controller(
        self,
        location_id: str,
        mac: str,
        host: str,
        port: int,
        info: dict[str, Any],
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
            existing = next(
                (item for item in controllers if item.get("mac") == mac),
                None,
            )
            if existing is not None:
                if str(entry.data.get(CONF_LOCATION_ID, "")) != location_id:
                    return self.async_abort(
                        reason="controller_already_configured"
                    )
                updated = [
                    {**item, **controller} if item.get("mac") == mac else item
                    for item in controllers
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
                        CONF_CONTROLLERS: [*controllers, controller],
                    },
                    title=entry.title,
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="controller_added")

        # The location ID becomes the permanent config-entry identity only
        # after the user has confirmed the discovered controller.
        await self.async_set_unique_id(location_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=location_id,
            data={
                CONF_LOCATION_ID: location_id,
                CONF_CONTROLLERS: [controller],
            },
        )
