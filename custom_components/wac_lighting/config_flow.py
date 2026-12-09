"""Config flow for WAC Lighting locations and controllers."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import CONF_CONTROLLERS, CONF_LOCATION_ID, DEFAULT_PORT, DOMAIN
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
        """Create a discovery card without contacting the discovered device."""
        host = str(discovery_info.ip_address)
        port = discovery_info.port or DEFAULT_PORT
        discovery_name = str(discovery_info.name).split(".", 1)[0]
        # Use mDNS identity only to deduplicate pending discovery flows. The
        # controller's hardware identity is obtained only after user consent.
        await self.async_set_unique_id(f"zeroconf_{discovery_name}")
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": discovery_name}
        self._discovery = {
            CONF_HOST: host,
            CONF_PORT: port,
            "suggested_name": discovery_name,
        }
        return self.async_show_form(step_id="confirm")

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Query the controller only after the user accepts discovery."""
        discovery = self._discovery
        if user_input is None:
            return self.async_show_form(step_id="confirm")

        host = discovery[CONF_HOST]
        port = discovery[CONF_PORT]
        try:
            info = await self._async_read_device_info(host, port)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not query confirmed WAC controller at %s:%s: %s",
                host, port, err,
            )
            return self.async_abort(reason="cannot_connect")

        location_id = str(info.get("locationId") or "").strip()
        mac = _normalise_mac(info.get("staMac"))
        if not location_id:
            return self.async_abort(reason="missing_location_id")
        if mac is None:
            return self.async_abort(reason="invalid_mac")

        self._discovery.update({
            "info": info,
            "location_id": location_id,
            "mac": mac,
        })
        return self.async_show_form(
            step_id="configure_controller",
            data_schema=vol.Schema({
                vol.Required(
                    "name",
                    default=str(info.get("deviceName") or discovery["suggested_name"]),
                ): str,
                vol.Required(
                    "location_name",
                    default=location_id,
                ): str,
                vol.Optional("area_id"): selector.AreaSelector(),
            }),
        )

    async def async_step_configure_controller(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Save the confirmed controller with its chosen name and area."""
        if user_input is None:
            return self.async_abort(reason="unknown")
        discovery = self._discovery
        return await self._async_add_controller(
            discovery["location_id"],
            discovery["mac"],
            discovery[CONF_HOST],
            discovery[CONF_PORT],
            discovery["info"],
            name=str(user_input["name"]).strip(),
            location_name=str(user_input["location_name"]).strip(),
            area_id=user_input.get("area_id"),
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
        *,
        name: str | None = None,
        location_name: str | None = None,
        area_id: str | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Create a location entry or add/update one of its controllers."""
        controller = {
            "mac": mac,
            "host": host,
            "port": port,
        }
        device_name = str(info.get("deviceName") or "").strip()
        if device_name:
            controller["device_name"] = device_name
        if name:
            controller["name"] = name
        if area_id:
            controller["area_id"] = area_id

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
                    title=location_name or entry.title,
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
                    title=location_name or entry.title,
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="controller_added")

        # The location ID becomes the permanent config-entry identity only
        # after the user has confirmed the discovered controller.
        await self.async_set_unique_id(location_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=location_name or location_id,
            data={
                CONF_LOCATION_ID: location_id,
                CONF_CONTROLLERS: [controller],
            },
        )
