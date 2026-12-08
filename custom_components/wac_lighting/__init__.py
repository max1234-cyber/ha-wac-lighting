"""Set up the WAC Lighting installation."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import (
    CONF_FIRMWARE_VERSION,
    CONF_MAC,
    DOMAIN,
    INSTALLATION_DEVICE_IDENTIFIER,
    MANUFACTURER,
    MODEL,
)
from .coordinator import WACDataUpdateCoordinator
from .runtime import WACControllerRuntime, WACInstallationRuntime

PLATFORMS = ["light", "sensor"]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up all physical controllers in one logical installation."""
    # Give the logical installation a stable, descriptive title independent of
    # whichever controller happened to be discovered first.
    if entry.title != "WAC Lighting":
        hass.config_entries.async_update_entry(entry, title="WAC Lighting")

    # Subentry titles identify the controller connection; the actual hardware
    # device below uses the controller's API-reported deviceName.
    for subentry in entry.subentries.values():
        if subentry.subentry_type != "controller":
            continue
        mac = str(subentry.data.get(CONF_MAC) or "").replace(":", "").replace("-", "")
        host = str(subentry.data.get(CONF_HOST) or "unknown")
        subentry_title = f"Controller {mac[-4:]}" if len(mac) == 12 else f"Controller at {host}"
        if subentry.title != subentry_title:
            hass.config_entries.async_update_subentry(entry, subentry, title=subentry_title)

    controller_configs: list[tuple[str | None, str, str, dict[str, Any]]] = [
        (subentry.subentry_id, subentry.unique_id, subentry.title, dict(subentry.data))
        for subentry in entry.subentries.values()
        if subentry.subentry_type == "controller"
    ]

    controllers: list[WACControllerRuntime] = []
    device_registry = dr.async_get(hass)
    installation_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, INSTALLATION_DEVICE_IDENTIFIER)},
        manufacturer=MANUFACTURER,
        model="ColorScaping Installation",
        name="WAC Lighting Installation",
    )

    for subentry_id, unique_id, title, data in controller_configs:
        host = str(data[CONF_HOST])
        port = int(data.get(CONF_PORT, 80))
        identifier = unique_id
        coordinator = WACDataUpdateCoordinator(hass, host, port)

        # One offline controller must not prevent other controllers from loading.
        try:
            await coordinator.async_refresh()
        except Exception:  # noqa: BLE001 - isolate unexpected controller failures
            _LOGGER.exception(
                "Unexpected refresh failure for WAC controller %s (%s:%s)",
                title,
                host,
                port,
            )
        try:
            coordinator.device_info = await coordinator.api.read_device_info()
        except Exception:  # noqa: BLE001 - controller metadata is diagnostic only
            _LOGGER.warning(
                "Could not read metadata from WAC controller %s (%s:%s)",
                title,
                host,
                port,
                exc_info=True,
            )

        # The controller's own name from POST /device {"query": true} is
        # authoritative for the HA device. Fall back to the discovered/configured
        # subentry title when the API metadata is unavailable.
        api_name = str(coordinator.device_info.get("deviceName") or "").strip()
        device_name = api_name or title or host
        device_kwargs: dict[str, Any] = {
            "config_entry_id": entry.entry_id,
            "identifiers": {(DOMAIN, identifier)},
            "manufacturer": MANUFACTURER,
            "model": MODEL,
            "name": device_name,
            "configuration_url": f"http://{host}:{port}",
            "serial_number": data.get(CONF_MAC),
            "via_device": (DOMAIN, INSTALLATION_DEVICE_IDENTIFIER),
            "sw_version": (
                data.get(CONF_FIRMWARE_VERSION)
                or coordinator.device_info.get("fwVer")
                or None
            ),
        }
        if subentry_id is not None:
            device_kwargs["config_subentry_id"] = subentry_id
        device = device_registry.async_get_or_create(**device_kwargs)
        # Existing registry devices must also pick up a changed API-reported name.
        device = device_registry.async_update_device(device.id, name=device_name)

        controllers.append(
            WACControllerRuntime(
                subentry_id=subentry_id,
                title=device_name,
                data=data,
                identifier=identifier,
                coordinator=coordinator,
                device_id=device.id,
            )
        )

    if not controllers:
        _LOGGER.info("WAC installation %s has no controllers configured yet", entry.title)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = WACInstallationRuntime(controllers)

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the installation platforms and coordinators."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        installation: WACInstallationRuntime | None = hass.data.get(DOMAIN, {}).pop(
            entry.entry_id, None
        )
        if installation is not None:
            await asyncio.gather(
                *(
                    controller.coordinator.async_shutdown()
                    for controller in installation.controllers
                )
            )
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the installation after a controller subentry changes."""
    await hass.config_entries.async_reload(entry.entry_id)
