"""WAC Lighting integration setup."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import (
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    CONTROLLER_MODEL,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .coordinator import WACDataUpdateCoordinator

PLATFORMS = ["light"]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one logical WAC location and all of its controllers."""
    coordinator = WACDataUpdateCoordinator(hass, entry)
    device_registry = dr.async_get(hass)
    location_id = str(entry.data[CONF_LOCATION_ID])
    location_identifier = (DOMAIN, f"location_{location_id}")

    location_device = device_registry.async_get_or_create(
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

    try:
        await coordinator.async_refresh_inventory()
    except Exception:
        _LOGGER.exception("Failed to load WAC location %s", location_id)
        raise

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a WAC location."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
