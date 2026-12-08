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

PLATFORMS = ["light", "sensor"]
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
        controller_name = controller.get(CONF_NAME) or f"WAC Controller {mac[-5:].replace(':', '')}"
        identifiers = {(DOMAIN, f"controller_{mac}")}
        if hasattr(device_registry, "async_get_or_create_child"):
            device_registry.async_get_or_create_child(
                config_entry_id=entry.entry_id,
                parent_device_id=location_device.id,
                identifiers=identifiers,
                name=controller_name,
            )
        else:
            # Older Home Assistant releases do not support child devices yet.
            device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers=identifiers,
                via_device=location_identifier,
                manufacturer=MANUFACTURER,
                model=CONTROLLER_MODEL,
                name=controller_name,
                configuration_url=f"http://{controller[CONF_HOST]}:{int(controller[CONF_PORT])}",
                serial_number=mac,
                sw_version=controller.get(CONF_FIRMWARE_VERSION) or None,
            )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await coordinator.async_refresh_inventory()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a WAC location."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: ConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Remove a controller child device and its configuration.

    The location device itself is not removable through this callback. Removing
    the final controller removes the whole config entry and therefore the
    now-empty location.
    """
    controller_mac = next(
        (
            identifier.removeprefix("controller_")
            for domain, identifier in device_entry.identifiers
            if domain == DOMAIN and identifier.startswith("controller_")
        ),
        None,
    )
    if controller_mac is None:
        return False

    controllers = entry.data.get(CONF_CONTROLLERS, [])
    remaining = [
        controller for controller in controllers
        if controller.get(CONF_MAC) != controller_mac
    ]
    if len(remaining) == len(controllers):
        # Do not remove devices that are not part of this location entry.
        return False

    if not remaining:
        await hass.config_entries.async_remove(entry.entry_id)
        return True

    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_CONTROLLERS: remaining},
    )
    await hass.config_entries.async_reload(entry.entry_id)
    return True



async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    """Return controller metadata and connection diagnostics."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    return {
        "location_id": coordinator.location_id,
        "controllers": {
            mac: {
                "name": coordinator.controllers[mac].get(CONF_NAME),
                "host": coordinator.controllers[mac].get(CONF_HOST),
                "device_info": coordinator.controller_info.get(mac, {}),
                "last_error": coordinator.controller_errors.get(mac),
            }
            for mac in coordinator.controllers
        },
    }
