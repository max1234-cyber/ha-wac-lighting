"""Config flow for WAC Lighting."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components.zeroconf import ZeroconfServiceInfo
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback

from .const import (
    CONF_FIRMWARE_VERSION,
    CONF_MAC,
    CONF_PROTOCOL,
    CONF_PROTOCOL_VERSION,
    DEFAULT_PORT,
    DOMAIN,
    EXPECTED_PROTOCOL,
)


def _normalise_properties(properties: dict[Any, Any]) -> dict[str, str]:
    """Normalise Zeroconf TXT keys and values."""
    result: dict[str, str] = {}
    for key, value in properties.items():
        if isinstance(key, bytes):
            key = key.decode("utf-8", errors="replace")
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        result[str(key).strip().casefold()] = str(value).strip()
    return result


def _normalise_mac(value: str) -> str | None:
    """Return a canonical MAC address, or None if invalid."""
    compact = re.sub(r"[^0-9A-Fa-f]", "", value)
    if len(compact) != 12:
        return None
    return ":".join(compact[index : index + 2] for index in range(0, 12, 2)).upper()


def _device_name(service_name: str, mac: str) -> str:
    """Create a readable name from the advertised service instance."""
    name = service_name.removesuffix("._easylink._tcp.local.")
    name = name.removesuffix("._easylink._tcp")
    name = name.removesuffix(".local.")
    return name or f"WAC ColorScaping {mac[-5:].replace(':', '')}"


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for WAC Lighting."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict[str, Any] = {}

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> config_entries.ConfigFlowResult:
        """Handle a device discovered via Zeroconf."""
        properties = _normalise_properties(discovery_info.properties)
        protocol = properties.get("protocol", "")
        if protocol.casefold() != EXPECTED_PROTOCOL.casefold():
            return self.async_abort(reason="not_supported")

        mac = _normalise_mac(properties.get("mac", ""))
        if mac is None:
            return self.async_abort(reason="invalid_mac")

        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured(
            updates={
                CONF_HOST: str(discovery_info.ip_address),
                CONF_PORT: discovery_info.port or DEFAULT_PORT,
                CONF_FIRMWARE_VERSION: properties.get("firmware ver", ""),
                CONF_PROTOCOL_VERSION: properties.get("protocol ver", ""),
            }
        )

        self._discovered = {
            CONF_HOST: str(discovery_info.ip_address),
            CONF_PORT: discovery_info.port or DEFAULT_PORT,
            CONF_NAME: _device_name(discovery_info.name, mac),
            CONF_MAC: mac,
            CONF_PROTOCOL: protocol,
            CONF_PROTOCOL_VERSION: properties.get("protocol ver", ""),
            CONF_FIRMWARE_VERSION: properties.get("firmware ver", ""),
        }
        self.context["title_placeholders"] = {"name": self._discovered[CONF_NAME]}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm adding the discovered transformer."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._discovered[CONF_NAME],
                data=self._discovered,
            )

        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": self._discovered[CONF_NAME],
                "host": self._discovered[CONF_HOST],
                "mac": self._discovered[CONF_MAC],
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow."""
        return WACLightingOptionsFlow()


class WACLightingOptionsFlow(config_entries.OptionsFlow):
    """Handle WAC Lighting options."""

    def __init__(self) -> None:
        """Initialise options flow."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """No options are currently configurable."""
        return self.async_abort(reason="no_options")
