"""WAC Lighting integration setup."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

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
    location_name = entry.data.get(CONF_LOCATION_NAME) or entry.title

    # Keep the config entry uniquely identifiable by immutable WAC location
    # ID. The location device carries the editable, user-facing location name.
    entry_title = f"WAC Lighting {location_id}"
    if entry.title != entry_title:
        hass.config_entries.async_update_entry(entry, title=entry_title)

    location_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={location_identifier},
        manufacturer=MANUFACTURER,
        model=MODEL,
        name=entry.data.get(CONF_LOCATION_NAME) or entry.title,
    )

    # Keep the integration-provided device name aligned with the configured
    # location name. Home Assistant still gives name_by_user precedence.
    if location_device.name != location_name:
        device_registry.async_update_device(location_device.id, name=location_name)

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

    async def refresh_inventory(_now) -> None:
        """Periodically reconcile the complete WAC location inventory."""
        await coordinator.async_refresh_inventory()

    entry.async_on_unload(
        async_track_time_interval(hass, refresh_inventory, timedelta(hours=1))
    )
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
    """Remove a location and all controllers, or remove one controller.

    Removing the location device removes its entire config entry, including
    every controller and all location-wide entities. Removing a controller
    child device only removes that controller and its fixture entities.
    """
    is_location_device = any(
        domain == DOMAIN
        and identifier == f"location_{entry.data[CONF_LOCATION_ID]}"
        for domain, identifier in device_entry.identifiers
    )
    if is_location_device:
        await hass.config_entries.async_remove(entry.entry_id)
        return True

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

    # Fixture lights belong to an individual controller and should be
    # removed with it. Group lights are location-wide: leave them registered
    # and let the next setup rebuild them from the remaining controllers.
    entity_registry = er.async_get(hass)
    location_id = str(entry.data[CONF_LOCATION_ID])
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if (
            entity.domain == "light"
            and entity.unique_id.startswith(f"{location_id}_{controller_mac}_")
        ):
            entity_registry.async_remove(entity.entity_id)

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
