"""WAC Lighting integration setup and config-entry migration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    CONTROLLER_MODEL,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .coordinator import WACApi, WACDataUpdateCoordinator

PLATFORMS = ["light", "sensor"]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate a single-controller entry to a location with controller records."""
    if entry.version > 2:
        return False
    if entry.version == 2:
        return True

    host = entry.data.get(CONF_HOST)
    port = int(entry.data.get(CONF_PORT, 80))
    if not host:
        return False
    api = WACApi(async_get_clientsession(hass), host, port)
    try:
        info = await api.read_device_info()
    except HomeAssistantError:
        _LOGGER.exception("Unable to migrate WAC entry %s: controller query failed", entry.entry_id)
        return False

    location_id = info.get("locationId")
    mac = entry.data.get(CONF_MAC) or info.get("staMac") or info.get("mac")
    if location_id is None or not mac:
        _LOGGER.error(
            "Unable to migrate WAC entry %s: /device did not provide locationId and MAC",
            entry.entry_id,
        )
        return False

    controller = {
        CONF_HOST: host,
        CONF_PORT: port,
        CONF_MAC: str(mac).upper(),
        CONF_NAME: str(info.get("deviceName") or entry.title),
        CONF_FIRMWARE_VERSION: str(
            entry.data.get(CONF_FIRMWARE_VERSION)
            or info.get("firmwareVersion")
            or ""
        ),
    }
    location_name = str(info.get("locationName") or entry.title)
    hass.config_entries.async_update_entry(
        entry,
        title=location_name,
        data={
            CONF_LOCATION_ID: str(location_id),
            CONF_LOCATION_NAME: location_name,
            CONF_CONTROLLERS: [controller],
        },
        version=2,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one logical WAC location and all of its controllers."""
    coordinator = WACDataUpdateCoordinator(hass, entry)
    device_registry = dr.async_get(hass)
    location_id = str(entry.data[CONF_LOCATION_ID])
    location_identifier = (DOMAIN, f"location_{location_id}")

    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={location_identifier},
        manufacturer=MANUFACTURER,
        model=MODEL,
        name=entry.title,
    )

    for controller in entry.data[CONF_CONTROLLERS]:
        mac = controller[CONF_MAC]
        host = controller[CONF_HOST]
        port = int(controller[CONF_PORT])
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"controller_{mac}")},
            via_device=location_identifier,
            manufacturer=MANUFACTURER,
            model=CONTROLLER_MODEL,
            name=controller.get(CONF_NAME) or f"WAC Controller {mac[-5:].replace(':', '')}",
            configuration_url=f"http://{host}:{port}",
            serial_number=mac,
            sw_version=controller.get(CONF_FIRMWARE_VERSION) or None,
        )

    await coordinator.async_refresh_inventory()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a WAC location."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
