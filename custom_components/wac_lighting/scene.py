"""WAC automation entities exposed as Home Assistant scenes."""
from __future__ import annotations

from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_LOCATION_ID, DOMAIN
from .coordinator import WACDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create scenes for WAC automations in this location."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    location_id = str(entry.data[CONF_LOCATION_ID])
    location_identifier = (DOMAIN, f"location_{location_id}")
    device_registry = dr.async_get(hass)
    location_device = next(
        (
            device for device in device_registry.devices.values()
            if location_identifier in device.identifiers
            and entry.entry_id in device.config_entries
        ),
        None,
    )
    if location_device is None:
        return

    entities: dict[int, WACAutomationScene] = {}

    def reconcile() -> None:
        current = set(coordinator.automations)
        for address in set(entities) - current:
            entity = entities.pop(address)
            hass.async_create_task(entity.async_remove(force_remove=True))

        new_entities: list[WACAutomationScene] = []
        for address, automation in coordinator.automations.items():
            if address in entities:
                entities[address].update_automation(automation)
            else:
                entity = WACAutomationScene(
                    coordinator, location_id, address, automation,
                )
                entities[address] = entity
                new_entities.append(entity)
        if new_entities:
            async_add_entities(new_entities)

    reconcile()
    entry.async_on_unload(coordinator.async_add_listener(reconcile))


class WACAutomationScene(
    CoordinatorEntity[WACDataUpdateCoordinator], Scene
):
    """A WAC automation that can be activated as a Home Assistant scene."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:palette"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        location_id: str,
        address: int,
        automation: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._address = address
        self._automation: dict[str, Any] = {}
        self._attr_unique_id = f"{location_id}_automation_{address}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"location_{location_id}")}
        }
        self._automation = dict(automation)

    @property
    def name(self) -> str:
        return str(
            self._automation.get("name")
            or f"WAC automation {self._address}"
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        automation_type = self._automation.get("type", 1)
        type_names = {1: "standard", 2: "occupancy", 3: "daylight"}
        return {
            "automation_address": self._address,
            "automation_type": type_names.get(
                automation_type, str(automation_type)
            ),
            "enabled": self._automation.get("enabled", True),
            "controllers": sorted(self._automation.get("controllers", set())),
        }

    def update_automation(self, automation: dict[str, Any]) -> None:
        """Update the displayed name and metadata from the latest inventory."""
        previous = self._automation
        self._automation = dict(automation)
        if self._automation != previous:
            self.async_write_ha_state()

    async def async_activate(self, **kwargs: Any) -> None:
        """Run the automation on the WAC controller(s)."""
        await self.coordinator.async_activate_automation(self._address)
