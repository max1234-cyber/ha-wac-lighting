"""Controller actions for WAC Lighting."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_HOST, CONF_MAC, CONF_PORT, DOMAIN, MANUFACTURER, MODEL
from .coordinator import WACDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up controller action buttons."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    mac = entry.data.get(CONF_MAC)
    identifier = mac or f"manual-{entry.data[CONF_HOST].casefold()}-{entry.data[CONF_PORT]}"
    async_add_entities([WACRefreshButton(coordinator, entry, identifier)])


class WACRefreshButton(CoordinatorEntity[WACDataUpdateCoordinator], ButtonEntity):
    """Force an immediate inventory and state refresh from this controller."""

    _attr_has_entity_name = True
    _attr_name = "Refresh"
    _attr_icon = "mdi:refresh"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        identifier: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{identifier}_refresh"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, identifier)},
            "name": entry.title,
            "manufacturer": MANUFACTURER,
            "model": MODEL,
        }

    async def async_press(self) -> None:
        """Request an immediate refresh from this physical controller."""
        await self.coordinator.async_request_refresh()
