"""Config flow for WAC Lighting locations and controllers."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_CONTROLLERS,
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


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add controllers to a logical WAC location."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Add a controller using only its network address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            api = WACApi(
                async_get_clientsession(self.hass), host, port
            )
            try:
                info = await api.read_device_info()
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
                        location_id, mac, host, port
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
        """Handle Zeroconf discovery when it is enabled in the manifest.

        This step is intentionally retained for testing and future use.
        Automatic discovery remains disabled while the manifest omits the
        zeroconf service declaration.
        """
        host = str(discovery_info.ip_address)
        port = discovery_info.port or DEFAULT_PORT
        api = WACApi(async_get_clientsession(self.hass), host, port)
        try:
            info = await api.read_device_info()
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

        return await self._async_add_controller(location_id, mac, host, port)

    async def _async_add_controller(
        self, location_id: str, mac: str, host: str, port: int
    ) -> config_entries.ConfigFlowResult:
        """Create a location entry or add/update one of its controllers."""
        controller = {
            "mac": mac,
            "host": host,
            "port": port,
        }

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
                    controller if item.get("mac") == mac else item
                    for item in controllers
                ]
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_CONTROLLERS: updated},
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
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="controller_added")

        await self.async_set_unique_id(location_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"WAC Lighting {location_id}",
            data={
                CONF_LOCATION_ID: location_id,
                CONF_CONTROLLERS: [controller],
            },
        )
