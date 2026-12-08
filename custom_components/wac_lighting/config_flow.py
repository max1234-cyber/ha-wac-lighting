"""Config flow for a WAC ColorScaping installation."""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigSubentry, ConfigSubentryFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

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
SUBENTRY_TYPE_CONTROLLER = "controller"
INSTALLATION_UNIQUE_ID = "wac-colorscaping-installation"


def _normalise_properties(properties: Mapping[Any, Any]) -> dict[str, str]:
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
    """Extract the device name from the mDNS service instance."""
    name = service_name.strip()
    for suffix in ("._easylink._tcp.local.", "._easylink._tcp", ".local."):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    if name:
        return name
    if mac:
        return f"WAC ColorScaping {mac[-5:].replace(':', '')}"
    return "WAC ColorScaping Transformer"


def _controller_unique_id(data: Mapping[str, Any]) -> str:
    """Build a stable identifier for a physical controller."""
    if mac := data.get(CONF_MAC):
        return str(mac).upper()
    return f"manual-{str(data[CONF_HOST]).casefold()}-{int(data.get(CONF_PORT, DEFAULT_PORT))}"


def _controller_data(host: str, port: int, name: str, properties: Mapping[str, Any] | None = None,
                     mac: str | None = None) -> dict[str, Any]:
    """Build the stored controller configuration."""
    properties = properties or {}
    data: dict[str, Any] = {
        CONF_HOST: host,
        CONF_PORT: port,
        CONF_NAME: name,
        CONF_PROTOCOL: properties.get("protocol", EXPECTED_PROTOCOL),
        CONF_PROTOCOL_VERSION: properties.get("protocol ver", ""),
        CONF_FIRMWARE_VERSION: properties.get("firmware ver", ""),
    }
    if mac:
        data[CONF_MAC] = mac
    return data


def _subentry_data(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return a ConfigSubentry data dictionary."""
    return {
        "subentry_type": SUBENTRY_TYPE_CONTROLLER,
        "title": str(data[CONF_NAME]),
        "data": dict(data),
        "unique_id": _controller_unique_id(data),
    }


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create one installation entry containing one or more controllers."""

    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return supported config subentry flows."""
        return {SUBENTRY_TYPE_CONTROLLER: WACControllerSubentryFlow}

    def __init__(self) -> None:
        self._discovered: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Set up an installation and its first controller manually."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, error = await self._validate_controller(user_input)
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(INSTALLATION_UNIQUE_ID)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=data[CONF_NAME],
                    data={},
                    subentries=[_subentry_data(data)],
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
                    vol.Optional(CONF_MAC, default=""): str,
                    vol.Optional(CONF_NAME): str,
                }
            ),
            errors=errors,
        )

    async def _validate_controller(
        self, user_input: Mapping[str, Any]
    ) -> tuple[dict[str, Any], str | None]:
        """Validate a controller's API before saving it."""
        host = str(user_input[CONF_HOST]).strip()
        port = int(user_input.get(CONF_PORT, DEFAULT_PORT))
        mac_input = str(user_input.get(CONF_MAC, "")).strip()
        mac = _normalise_mac(mac_input) if mac_input else None
        if mac_input and mac is None:
            return {}, "invalid_mac"
        api = WACApi(async_get_clientsession(self.hass), host, port)
        try:
            response = await api.post("/fixture", {"action": 5})
            if not isinstance(response.get("addr"), list):
                raise HomeAssistantError(
                    "WAC fixture-list response did not contain an address list"
                )
        except (HomeAssistantError, OSError) as err:
            _LOGGER.warning("Could not validate WAC controller %s:%s: %s", host, port, err)
            return {}, "cannot_connect"
        name = str(user_input.get(CONF_NAME) or "").strip()
        if not name:
            name = f"WAC ColorScaping {mac[-5:].replace(':', '')}" if mac else host
        return _controller_data(host, port, name, mac=mac), None

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> config_entries.ConfigFlowResult:
        """Add an mDNS-discovered controller to the installation."""
        properties = _normalise_properties(discovery_info.properties)
        protocol = properties.get("protocol", "")
        if protocol.casefold() != EXPECTED_PROTOCOL.casefold():
            _LOGGER.debug(
                "Ignoring unsupported WAC service %s with protocol %r",
                discovery_info.name,
                protocol,
            )
            return self.async_abort(reason="not_supported")

        advertised_mac = properties.get("mac", "")
        mac = _normalise_mac(advertised_mac) if advertised_mac else None
        if advertised_mac and mac is None:
            _LOGGER.warning(
                "Ignoring WAC service %s with invalid MAC %r",
                discovery_info.name,
                advertised_mac,
            )
            return self.async_abort(reason="invalid_mac")

        host = str(discovery_info.ip_address)
        port = discovery_info.port or DEFAULT_PORT
        name = _device_name(discovery_info.name, mac)
        data = _controller_data(host, port, name, properties, mac)
        unique_id = _controller_unique_id(data)

        entries = self.hass.config_entries.async_entries(DOMAIN)
        if entries:
            # This integration models one physical WAC installation. Subsequent
            # mDNS discoveries are new controller subentries, not new hubs.
            entry = entries[0]
            if any(item.unique_id == unique_id for item in entry.subentries.values()):
                return self.async_abort(reason="already_configured")
            legacy_id = _controller_unique_id(entry.data) if CONF_HOST in entry.data else None
            if legacy_id == unique_id:
                return self.async_abort(reason="already_configured")
            self.hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=MappingProxyType(data),
                    subentry_type=SUBENTRY_TYPE_CONTROLLER,
                    title=name,
                    unique_id=unique_id,
                ),
            )
            _LOGGER.info("Added discovered WAC controller %s at %s:%s", name, host, port)
            return self.async_abort(reason="controller_added")

        await self.async_set_unique_id(INSTALLATION_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        self._discovered = data
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm the first discovered controller and installation."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._discovered[CONF_NAME],
                data={},
                subentries=[_subentry_data(self._discovered)],
            )
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": self._discovered[CONF_NAME],
                "host": self._discovered[CONF_HOST],
                "mac": self._discovered.get(CONF_MAC, "not advertised"),
            },
        )


class WACControllerSubentryFlow(ConfigSubentryFlow):
    """Add or reconfigure one physical WAC controller."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        """Add another controller manually."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input.get(CONF_PORT, DEFAULT_PORT))
            mac_input = str(user_input.get(CONF_MAC, "")).strip()
            mac = _normalise_mac(mac_input) if mac_input else None
            if mac_input and mac is None:
                errors[CONF_MAC] = "invalid_mac"
            else:
                api = WACApi(async_get_clientsession(self.hass), host, port)
                try:
                    response = await api.post("/fixture", {"action": 5})
                    if not isinstance(response.get("addr"), list):
                        raise HomeAssistantError("Invalid fixture-list response")
                except (HomeAssistantError, OSError) as err:
                    _LOGGER.warning("Could not validate WAC controller %s:%s: %s", host, port, err)
                    errors["base"] = "cannot_connect"
                else:
                    name = str(user_input.get(CONF_NAME) or "").strip()
                    if not name:
                        name = f"WAC ColorScaping {mac[-5:].replace(':', '')}" if mac else host
                    data = _controller_data(host, port, name, mac=mac)
                    return self.async_create_entry(
                        title=name, data=data, unique_id=_controller_unique_id(data)
                    )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
                    vol.Optional(CONF_MAC, default=""): str,
                    vol.Optional(CONF_NAME): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        """Change a controller's address or display name."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input.get(CONF_PORT, DEFAULT_PORT))
            mac_input = str(user_input.get(CONF_MAC, "")).strip()
            mac = _normalise_mac(mac_input) if mac_input else None
            if mac_input and mac is None:
                errors[CONF_MAC] = "invalid_mac"
            else:
                api = WACApi(async_get_clientsession(self.hass), host, port)
                try:
                    await api.post("/fixture", {"action": 5})
                except (HomeAssistantError, OSError):
                    errors["base"] = "cannot_connect"
                else:
                    name = str(user_input.get(CONF_NAME) or "").strip() or host
                    data = _controller_data(host, port, name, mac=mac)
                    return self.async_update_and_abort(
                        entry,
                        subentry,
                        title=name,
                        data=data,
                        unique_id=_controller_unique_id(data),
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_HOST): str,
                        vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
                        vol.Optional(CONF_MAC, default=""): str,
                        vol.Optional(CONF_NAME): str,
                    }
                ),
                subentry.data,
            ),
            errors=errors,
        )
