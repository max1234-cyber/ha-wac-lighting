"""Diagnostic entities for WAC controllers."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo
except ImportError:  # Home Assistant versions before child-device support
    ChildDeviceInfo = None
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_CONTROLLERS, CONF_LOCATION_ID, CONF_MAC, CONF_NAME, DOMAIN
from .coordinator import WACDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create one diagnostic connection sensor per controller."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    device_registry = dr.async_get(hass)
    location_device = device_registry.async_get_device(
        identifiers={(DOMAIN, f"location_{entry.data[CONF_LOCATION_ID]}")}
    )
    if location_device is None:
        return

    async_add_entities([
        WACControllerStatusSensor(
            coordinator, entry, controller, location_device.id
        )
        for controller in entry.data[CONF_CONTROLLERS]
    ])


class WACControllerStatusSensor(CoordinatorEntity[WACDataUpdateCoordinator], SensorEntity):
    """Expose the last observed connection status of a controller."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:lan-connect"
    _attr_has_entity_name = True
    _attr_name = "Connection"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        controller: dict,
        parent_device_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._mac = controller[CONF_MAC]
        self._host = controller["host"]
        self._firmware = controller.get("firmware_version") or None
        self._attr_unique_id = (
            f"{entry.data[CONF_LOCATION_ID]}_{self._mac}_connection"
        )
        identifiers = {(DOMAIN, f"controller_{self._mac}")}
        if ChildDeviceInfo is not None:
            self._attr_device_info = ChildDeviceInfo(
                identifiers=identifiers,
                parent_device_id=parent_device_id,
                name=controller.get(CONF_NAME),
            )
        else:
            self._attr_device_info = {"identifiers": identifiers}

    @property
    def native_value(self) -> str:
        """Return online or offline based on the most recent API request."""
        return "offline" if self.coordinator.controller_errors.get(self._mac) else "online"

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Expose useful controller connection details."""
        return {
            "mac_address": self._mac,
            "ip_address": self._host,
            "firmware_version": self._firmware,
            "last_error": self.coordinator.controller_errors.get(self._mac),
        }
