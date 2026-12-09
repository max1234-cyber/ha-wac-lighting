"""Manual refresh controls for WAC controllers."""
from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_CONTROLLERS, CONF_LOCATION_ID, CONF_MAC, DOMAIN
from .coordinator import WACDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create a refresh button on each controller device page."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    registry = dr.async_get(hass)
    location_identifier = (DOMAIN, f"location_{entry.data[CONF_LOCATION_ID]}")
    parent = next(
        (
            device for device in registry.devices.values()
            if location_identifier in device.identifiers
            and entry.entry_id in device.config_entries
        ),
        None,
    )
    if parent is None:
        return
    async_add_entities([
        WACControllerRefreshButton(coordinator, entry, controller)
        for controller in entry.data[CONF_CONTROLLERS]
    ])


class WACControllerRefreshButton(
    CoordinatorEntity[WACDataUpdateCoordinator], ButtonEntity
):
    """Refresh diagnostics and fixture states for one physical controller."""

    # Keep this as a normal entity (no diagnostic entity category) so Home
    # Assistant displays it in the device page's Controls section.
    _attr_has_entity_name = True
    _attr_name = "Refresh diagnostics and lights"
    _attr_icon = "mdi:refresh"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        controller: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._mac = controller[CONF_MAC]
        self._attr_unique_id = (
            f"{entry.data[CONF_LOCATION_ID]}_{self._mac}_refresh"
        )
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"controller_{self._mac}")},
            "via_device": (DOMAIN, f"location_{entry.data[CONF_LOCATION_ID]}"),
        }

    async def async_press(self) -> None:
        """Refresh this controller's /device diagnostics and fixture states."""
        await self.coordinator.async_refresh_controller(self._mac)
