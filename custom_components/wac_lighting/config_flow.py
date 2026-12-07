"""Config flow for WAC Lighting."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_FIRMWARE_VERSION,
    CONF_MAC,
    CONF_PROTOCOL,
    CONF_PROTOCOL_VERSION,
    DEFAULT_PORT,
    DOMAIN,
    EXPECTED_PROTOCOL,
)
from .coordinator import WACApi

_LOGGER = logging.getLogger(__name__)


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


def _device_name(service_name: str, mac: str | None = None) -> str:
    """Create a readable name from the advertised service instance."""
    name = service_name.removesuffix("._easylink._tcp.local.")
    name = name.removesuffix("._easylink._tcp")
    name = name.removesuffix(".local.")
    if name:
        return name
    return f"WAC ColorScaping {mac[-5:].replace(':', '')}" if mac else "WAC ColorScaping Transformer"


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for WAC Lighting."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Allow the transformer to be added manually."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            mac_input = str(user_input.get(CONF_MAC, "")).strip()
            mac = _normalise_mac(mac_input) if mac_input else None
            if mac_input and mac is None:
                errors[CONF_MAC] = "invalid_mac"
            else:
                api = WACApi(async_get_clientsession(self.hass), host, port)
                try:
                    # A successful fixture-list request verifies both reachability
                    # and that the endpoint speaks the WAC REST API.
                    response = await api.post("/fixture", {"action": 5})
                    if not isinstance(response.get("addr"), list):
                        raise HomeAssistantError(
                            "WAC fixture-list response did not contain an address list"
                        )
                except (HomeAssistantError, OSError) as err:
                    _LOGGER.warning(
                        "Manual WAC setup could not validate %s:%s: %s",
                        host,
                        port,
                        err,
                    )
                    errors["base"] = "cannot_connect"
                else:
                    # Prefer the hardware MAC as the stable ID. Manual setup can
                    # omit it, in which case use the supplied endpoint as a fallback.
                    unique_id = mac or f"manual-{host.casefold()}-{port}"
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured(
                        updates={CONF_HOST: host, CONF_PORT: port}
                    )
                    suffix = mac[-5:].replace(":", "") if mac else host
                    name = f"WAC ColorScaping {suffix}"
                    entry_data = {
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_NAME: name,
                        CONF_PROTOCOL: EXPECTED_PROTOCOL,
                        CONF_PROTOCOL_VERSION: "",
                        CONF_FIRMWARE_VERSION: "",
                    }
                    if mac:
                        entry_data[CONF_MAC] = mac
                    return self.async_create_entry(title=name, data=entry_data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
                    vol.Optional(CONF_MAC, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> config_entries.ConfigFlowResult:
        """Handle a device discovered via Zeroconf."""
        properties = _normalise_properties(discovery_info.properties)
        protocol = properties.get("protocol", "")
        if protocol.casefold() != EXPECTED_PROTOCOL.casefold():
            _LOGGER.warning(
                "Ignoring Zeroconf service %s at %s:%s: unsupported protocol %r "
                "(expected %r); TXT properties=%s",
                discovery_info.name,
                discovery_info.ip_address,
                discovery_info.port,
                protocol,
                EXPECTED_PROTOCOL,
                properties,
            )
            return self.async_abort(reason="not_supported")
        advertised_mac = properties.get("mac", "")
        mac = _normalise_mac(advertised_mac) if advertised_mac else None
        if advertised_mac and mac is None:
            _LOGGER.warning(
                "Ignoring WAC Zeroconf service %s at %s:%s: invalid MAC %r; "
                "TXT properties=%s",
                discovery_info.name,
                discovery_info.ip_address,
                discovery_info.port,
                advertised_mac,
                properties,
            )
            return self.async_abort(reason="invalid_mac")
        # The MAC is preferred, but some service advertisements may omit it.
        # In that case the Zeroconf service instance is the fallback unique ID.
        unique_id = mac or f"zeroconf-{discovery_info.name.casefold()}"
        await self.async_set_unique_id(unique_id)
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
            CONF_PROTOCOL: protocol,
            CONF_PROTOCOL_VERSION: properties.get("protocol ver", ""),
            CONF_FIRMWARE_VERSION: properties.get("firmware ver", ""),
        }
        if mac:
            self._discovered[CONF_MAC] = mac
        self.context["title_placeholders"] = {"name": self._discovered[CONF_NAME]}
        _LOGGER.info(
            "Discovered WAC ColorScaping transformer %s at %s:%s (MAC %s)",
            self._discovered[CONF_NAME],
            self._discovered[CONF_HOST],
            self._discovered[CONF_PORT],
            mac,
        )
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm adding the discovered transformer."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._discovered[CONF_NAME], data=self._discovered
            )
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": self._discovered[CONF_NAME],
                "host": self._discovered[CONF_HOST],
                "mac": self._discovered.get(CONF_MAC, "not advertised"),
            },
        )
