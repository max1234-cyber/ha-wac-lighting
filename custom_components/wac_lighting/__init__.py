"""WAC Lighting integration."""
from __future__ import annotations
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from .const import CONF_FIRMWARE_VERSION, CONF_HOST, CONF_MAC, CONF_PORT, DOMAIN, MANUFACTURER, MODEL
from .coordinator import WACDataUpdateCoordinator
PLATFORMS = ["light"]

async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a discovered WAC ColorScaping transformer."""
    device_registry = dr.async_get(hass)
    host, port = entry.data[CONF_HOST], entry.data[CONF_PORT]
    mac = entry.data.get(CONF_MAC)
    device_identifier = mac or f"manual-{host.casefold()}-{port}"
    firmware = entry.data.get(CONF_FIRMWARE_VERSION)
    device_registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, device_identifier)}, manufacturer=MANUFACTURER, model=MODEL, name=entry.title, configuration_url=f"http://{host}:{port}", serial_number=mac, sw_version=firmware or None)
    coordinator = WACDataUpdateCoordinator(hass, entry)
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
