"""Set up the WAC Lighting installation."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import CONF_FIRMWARE_VERSION, CONF_MAC, DOMAIN, MANUFACTURER, MODEL
from .coordinator import WACDataUpdateCoordinator
from .runtime import WACControllerRuntime, WACInstallationRuntime

PLATFORMS = ["light", "sensor"]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the WAC Lighting integration."""
    hass.data.setdefault(DOMAIN, {})
    return True


def _controller_identifier(data: dict[str, Any]) -> str:
    """Return a stable controller device identifier."""
    if mac := data.get(CONF_MAC):
        return str(mac).upper()
    return f"manual-{str(data[CONF_HOST]).casefold()}-{int(data[CONF_PORT])}"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up all physical controllers in one logical installation."""
    controller_configs: list[tuple[str | None, str, dict[str, Any]]] = [
        (subentry.subentry_id, subentry.title, dict(subentry.data))
        for subentry in entry.subentries.values()
        if subentry.subentry_type == "controller"
    ]

    # Compatibility while an old one-controller config entry remains installed.
    if not controller_configs and CONF_HOST in entry.data:
        controller_configs.append((None, entry.title, dict(entry.data)))

    controllers: list[WACControllerRuntime] = []
    device_registry = dr.async_get(hass)

    for subentry_id, title, data in controller_configs:
        host = str(data[CONF_HOST])
        port = int(data.get(CONF_PORT, 80))
        identifier = _controller_identifier(data)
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

        # Keep the mDNS/subentry title as the display name. The controller's
        # internal MyWAC name is retained as metadata rather than overwriting it.
        device_name = title or host
        device_kwargs: dict[str, Any] = {
            "config_entry_id": entry.entry_id,
            "identifiers": {(DOMAIN, identifier)},
            "manufacturer": MANUFACTURER,
            "model": MODEL,
            "name": device_name,
            "configuration_url": f"http://{host}:{port}",
            "serial_number": data.get(CONF_MAC),
            "sw_version": (
                data.get(CONF_FIRMWARE_VERSION)
                or coordinator.device_info.get("fwVer")
                or None
            ),
        }
        if subentry_id is not None:
            device_kwargs["config_subentry_id"] = subentry_id
        device = device_registry.async_get_or_create(**device_kwargs)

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
        _LOGGER.error("WAC installation %s has no configured controllers", entry.title)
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
