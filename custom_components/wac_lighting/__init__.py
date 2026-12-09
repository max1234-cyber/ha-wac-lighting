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
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_MAC,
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

    # The config-entry title is the user-selected name for the logical
    # location device.
    device_registry.async_update_device(
        location_device.id, name_by_user=entry.title
    )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await coordinator.async_refresh_inventory()

    for controller in entry.data[CONF_CONTROLLERS]:
        mac = controller[CONF_MAC]
        identifiers = {(DOMAIN, f"controller_{mac}")}
        # Use the live /device deviceName as the initial HA device name.
        # HA's device registry preserves a user-customized name_by_user.
        device_name = (
            controller.get("name")
            or coordinator.controller_info.get(mac, {}).get("deviceName")
            or f"WAC Controller {mac[-5:].replace(':', '')}"
        )
        if hasattr(device_registry, "async_get_or_create_child"):
            controller_device = device_registry.async_get_or_create_child(
                config_entry_id=entry.entry_id,
                parent_device_id=location_device.id,
                identifiers=identifiers,
                name=device_name,
            )
        else:
            controller_device = device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers=identifiers,
                via_device=location_identifier,
                manufacturer=MANUFACTURER,
                model=CONTROLLER_MODEL,
                name=device_name,
                configuration_url=(
                    f"http://{controller[CONF_HOST]}:"
                    f"{int(controller[CONF_PORT])}"
                ),
                serial_number=mac,
            )

        # Apply the name and area explicitly chosen in the discovery dialog.
        update: dict[str, str] = {}
        if controller.get("name"):
            update["name_by_user"] = controller["name"]
        if controller.get("area_id"):
            update["area_id"] = controller["area_id"]
        if update:
            # Child devices have a dedicated update API in current Home
            # Assistant. The legacy fallback creates regular devices instead.
            if hasattr(device_registry, "async_update_child_device"):
                device_registry.async_update_child_device(
                    controller_device.id, **update
                )
            else:
                device_registry.async_update_device(
                    controller_device.id, **update
                )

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
    """Remove a location and all controllers, or remove one controller."""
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
        return False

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
                "host": coordinator.controllers[mac].get(CONF_HOST),
                "device_info": coordinator.controller_info.get(mac, {}),
                "last_error": coordinator.controller_errors.get(mac),
            }
            for mac in coordinator.controllers
        },
    }
