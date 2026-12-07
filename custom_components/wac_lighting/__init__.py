"""WAC Lighting integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import (
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_MAC,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a discovered WAC ColorScaping transformer."""
    device_registry = dr.async_get(hass)
    host = entry.data[CONF_HOST]
    mac = entry.data[CONF_MAC]
    firmware = entry.data.get(CONF_FIRMWARE_VERSION)

    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, mac)},
        manufacturer=MANUFACTURER,
        model=MODEL,
        name=entry.title,
        configuration_url=f"http://{host}",
        serial_number=mac,
        sw_version=firmware or None,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return True
