"""WAC Lighting integration."""
from __future__ import annotations

import logging
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from .const import CONF_FIRMWARE_VERSION, CONF_HOST, CONF_MAC, CONF_PORT, DOMAIN, MANUFACTURER, MODEL
from .coordinator import WACDataUpdateCoordinator
PLATFORMS = ["light"]
_LOGGER = logging.getLogger(__name__)

async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a discovered WAC ColorScaping transformer."""
    host, port = entry.data[CONF_HOST], entry.data[CONF_PORT]
    mac = entry.data.get(CONF_MAC)
    device_identifier = mac or f"manual-{host.casefold()}-{port}"
    firmware = entry.data.get(CONF_FIRMWARE_VERSION)

    coordinator = WACDataUpdateCoordinator(hass, entry)
    device_name = entry.title
    try:
        device_info = await coordinator.api.read_device_info()
        reported_name = device_info.get("deviceName")
        if isinstance(reported_name, str) and reported_name.strip():
            device_name = reported_name.strip()
    except HomeAssistantError:  # Keep setup working if the query is unavailable.
        _LOGGER.debug(
            "Could not read WAC device name from %s; using config entry title",
            host,
            exc_info=True,
        )

    if device_name != entry.title:
        hass.config_entries.async_update_entry(entry, title=device_name)

    device_registry = dr.async_get(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, device_identifier)},
        manufacturer=MANUFACTURER,
        model=MODEL,
        name=device_name,
        configuration_url=f"http://{host}:{port}",
        serial_number=mac,
        sw_version=firmware or None,
    )
    if device.name != device_name:
        device_registry.async_update_device(device.id, name=device_name)

    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
