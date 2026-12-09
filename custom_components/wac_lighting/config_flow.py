"""Config flow for WAC Lighting locations and controllers."""
from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_AREA_ID,
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    CONF_MAC,
    CONF_PROTOCOL,
    CONF_PROTOCOL_VERSION,
    DEFAULT_PORT,
    DOMAIN,
    EXPECTED_PROTOCOL,
    ZEROCONF_SERVICE_TYPE,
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
    return ":".join(compact[index:index + 2] for index in range(0, 12, 2)).upper()


def _reported_mac(device_info: dict[str, Any], advertised_mac: str = "") -> str | None:
    """Prefer the API MAC, falling back to the Zeroconf TXT property."""
    for key in ("staMac", "mac", "macAddress"):
        value = device_info.get(key)
        if isinstance(value, str) and (mac := _normalise_mac(value)):
            return mac
    return _normalise_mac(advertised_mac) if advertised_mac else None


class WACLightingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add individual controllers to logical WAC locations."""

    VERSION = 1

    def __init__(self) -> None:
        self._controller: dict[str, Any] = {}
        self._location_id = ""
        self._location_name = ""
        self._controller_name = ""
        self._discovery_name = ""
        self._area_id: str | None = None

    async def _prepare_controller(
        self, host: str, port: int, advertised_mac: str = "",
        firmware: str = "", protocol_version: str = "",
        advertised_name: str = "",
    ) -> str | None:
        """Query the controller and prepare its location and identity."""
        api = WACApi(async_get_clientsession(self.hass), host, port)
        try:
            info = await api.read_device_info()
        except HomeAssistantError as err:
            _LOGGER.warning("Could not query WAC controller at %s:%s: %s", host, port, err)
            return "cannot_connect"

        location_id = info.get("locationId")
        if location_id is None or not str(location_id).strip():
            _LOGGER.error("WAC controller at %s:%s did not return locationId", host, port)
            return "missing_location_id"
        mac = _reported_mac(info, advertised_mac)
        if not mac:
            _LOGGER.error("WAC controller at %s:%s did not provide a valid MAC address", host, port)
            return "invalid_mac"

        device_name = info.get("deviceName")
        self._location_id = str(location_id).strip()
        self._location_name = self._location_id
        # The API's deviceName is the controller's friendly display name.
        # Keep the Zeroconf instance name separately for the discovery flow title.
        self._controller_name = str(
            device_name or advertised_name or f"WAC Controller {mac[-5:].replace(':', '')}"
        ).strip()
        self._controller = {
            CONF_HOST: host,
            CONF_PORT: port,
            CONF_MAC: mac,
            CONF_NAME: self._controller_name,
            CONF_FIRMWARE_VERSION: firmware or str(info.get("firmwareVersion") or ""),
            CONF_PROTOCOL_VERSION: protocol_version,
            CONF_PROTOCOL: EXPECTED_PROTOCOL,
        }
        return None

    def _existing_location(self) -> config_entries.ConfigEntry | None:
        """Return the config entry for this location, if it already exists."""
        return next(
            (
                entry for entry in self._async_current_entries()
                if str(entry.data.get(CONF_LOCATION_ID, "")) == self._location_id
            ),
            None,
        )

    @staticmethod
    def _device_name(advertised_name: str) -> str:
        """Strip the Zeroconf service suffix from its advertised instance name."""
        name = advertised_name.strip()
        suffix = f".{ZEROCONF_SERVICE_TYPE}"
        if name.casefold().endswith(suffix.casefold()):
            name = name[:-len(suffix)]
        return name.rstrip(".").strip()

    async def _add_controller(self) -> config_entries.ConfigFlowResult:
        """Create a location entry or append this controller to an existing one."""
        mac = self._controller[CONF_MAC]
        location_id = self._location_id
        current_entries = self._async_current_entries()
        existing_location = self._existing_location()
        for entry in current_entries:
            for controller in entry.data.get(CONF_CONTROLLERS, []):
                if controller.get(CONF_MAC) != mac:
                    continue
                if str(entry.data.get(CONF_LOCATION_ID, "")) == location_id:
                    updated_controller = dict(controller)
                    updated_controller.update(self._controller)
                    if self._area_id:
                        updated_controller[CONF_AREA_ID] = self._area_id
                    else:
                        updated_controller.pop(CONF_AREA_ID, None)
                    controllers = [
                        updated_controller if item.get(CONF_MAC) == mac else item
                        for item in entry.data[CONF_CONTROLLERS]
                    ]
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            **entry.data,
                            CONF_LOCATION_NAME: self._location_name,
                            CONF_CONTROLLERS: controllers,
                        },
                        title=entry.title,
                    )
                    await self.hass.config_entries.async_reload(entry.entry_id)
                    return self.async_abort(reason="controller_updated")
                return self.async_abort(reason="controller_already_configured")

        if existing_location is not None:
            controllers = [
                *existing_location.data.get(CONF_CONTROLLERS, []),
                self._controller,
            ]
            self.hass.config_entries.async_update_entry(
                existing_location,
                data={
                    **existing_location.data,
                    CONF_LOCATION_NAME: self._location_name,
                    CONF_CONTROLLERS: controllers,
                },
                title=existing_location.title,
            )
            await self.hass.config_entries.async_reload(existing_location.entry_id)
            return self.async_abort(reason="controller_added")

        await self.async_set_unique_id(location_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            # Keep the config entry uniquely identifiable without coupling
            # its title to the editable Home Assistant location-device name.
            title=f"WAC Lighting {location_id}",
            data={
                CONF_LOCATION_ID: location_id,
                CONF_LOCATION_NAME: self._location_name,
                CONF_CONTROLLERS: [self._controller],
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Add a controller by IP address or hostname."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            error = await self._prepare_controller(host, port)
            if error:
                errors["base"] = error
            else:
                return await self.async_step_confirm()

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
        """Handle a controller discovered via Zeroconf."""
        properties = _normalise_properties(discovery_info.properties)
        protocol = properties.get("protocol", "")
        if protocol.casefold() != EXPECTED_PROTOCOL.casefold():
            return self.async_abort(reason="not_supported")
        advertised_name = self._device_name(discovery_info.name)
        error = await self._prepare_controller(
            str(discovery_info.ip_address),
            discovery_info.port or DEFAULT_PORT,
            advertised_mac=properties.get("mac", ""),
            firmware=properties.get("firmware ver", ""),
            protocol_version=properties.get("protocol ver", ""),
            advertised_name=advertised_name,
        )
        if error:
            return self.async_abort(reason=error)

        # A controller may continue advertising itself over mDNS indefinitely.
        # Suppress the discovery flow as soon as its canonical MAC is known,
        # rather than showing a confirmation form for an existing controller.
        for entry in self._async_current_entries():
            for controller in entry.data.get(CONF_CONTROLLERS, []):
                if controller.get(CONF_MAC) != self._controller[CONF_MAC]:
                    continue
                if str(entry.data.get(CONF_LOCATION_ID, "")) == self._location_id:
                    return self.async_abort(reason="controller_already_added")
                return self.async_abort(reason="controller_already_configured")

        self._discovery_name = advertised_name

        # Let Home Assistant show its standard "Name and assign" dialog.
        # The /device response has already populated the location ID and
        # controller display name; an integration-specific confirmation form
        # here would duplicate the name and area fields in that dialog.
        return await self._add_controller()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the location name, controller name and controller area."""
        existing_location = self._existing_location()
        if existing_location is not None:
            location_identifier = (DOMAIN, f"location_{self._location_id}")
            location_device = next(
                (
                    device for device in dr.async_get(self.hass).devices.values()
                    if location_identifier in device.identifiers
                    and existing_location.entry_id in device.config_entries
                ),
                None,
            )
            self._location_name = (
                location_device.name_by_user or location_device.name
                if location_device is not None
                else None
            )
            if not self._location_name:
                return self.async_abort(reason="location_device_not_found")
        elif not self._location_name:
            self._location_name = self._location_id

        if user_input is not None:
            location_name = str(
                user_input.get(CONF_LOCATION_NAME)
                or self._location_name
                or self._location_id
            ).strip()
            controller_name = str(
                user_input.get("controller_name") or self._controller_name
            ).strip()
            self._location_name = location_name or self._location_id
            self._controller[CONF_NAME] = controller_name or self._controller_name
            self._area_id = user_input.get(CONF_AREA_ID)
            if self._area_id:
                self._controller[CONF_AREA_ID] = self._area_id
            else:
                self._controller.pop(CONF_AREA_ID, None)
            return await self._add_controller()

        self._area_id = None
        schema_fields = {}
        # A location name is configured once, when the first controller is
        # added. When adding another controller, retain the existing device's
        # name and show it in the confirmation description instead.
        if existing_location is None:
            schema_fields[vol.Required(
                CONF_LOCATION_NAME, default=self._location_name
            )] = str
        schema_fields[vol.Required(
            "controller_name", default=self._controller_name
        )] = str
        schema_fields[vol.Optional(CONF_AREA_ID)] = selector.AreaSelector()
        location_context = (
            f" Controller will be added to WAC location **{self._location_name}**."
            if existing_location is not None
            else ""
        )
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(schema_fields),
            description_placeholders={
                "discovery_name": self._discovery_name or self._controller_name,
                "controller_name": self._controller_name,
                "location_name": self._location_name,
                "location_context": location_context,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        """Return controller-management options flow."""
        return WACLightingOptionsFlow(config_entry)


class WACLightingOptionsFlow(config_entries.OptionsFlow):
    """Manage controller display names for a WAC location."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Allow controller display names to be edited."""
        controllers = self._config_entry.data.get(CONF_CONTROLLERS, [])
        if user_input is not None:
            updated = []
            for index, controller in enumerate(controllers):
                item = dict(controller)
                item[CONF_NAME] = str(
                    user_input.get(f"name_{index}", item[CONF_NAME])
                ).strip()
                updated.append(item)
            self.hass.config_entries.async_update_entry(
                self._config_entry,
                data={**self._config_entry.data, CONF_CONTROLLERS: updated},
            )
            await self.hass.config_entries.async_reload(self._config_entry.entry_id)
            return self.async_create_entry(title="", data={})

        schema = vol.Schema({
            vol.Optional(
                f"name_{index}", default=controller.get(CONF_NAME, controller[CONF_MAC])
            ): str
            for index, controller in enumerate(controllers)
        })
        return self.async_show_form(step_id="init", data_schema=schema)
