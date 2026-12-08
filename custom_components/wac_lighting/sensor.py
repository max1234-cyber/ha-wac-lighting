"""Diagnostic sensors for WAC controllers and fixtures."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .runtime import WACControllerRuntime, WACInstallationRuntime

ChildDeviceInfo = getattr(device_registry, "ChildDeviceInfo", None)


CONTROLLER_FIELDS = (
    ("reported_name", "Controller-reported name", "deviceName"),
    ("station_mac", "Station MAC", "staMac"),
    ("system_type", "System type", "systemType"),
    ("scm_version", "SCM version", "scmVer"),
    ("firmware_version", "Firmware version", "fwVer"),
    ("uptime", "Uptime", "uptimeSeconds"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create controller and fixture diagnostic sensors."""
    installation: WACInstallationRuntime = hass.data[DOMAIN][entry.entry_id]

    if not installation.controllers:
        async_add_entities([WACInstallationStatusSensor()])

    for controller in installation.controllers:
        controller_entities = [
            WACControllerDiagnosticSensor(controller, key, name, field)
            for key, name, field in CONTROLLER_FIELDS
        ]
        controller_entities.append(WACControllerConnectionSensor(controller))
        async_add_entities(controller_entities, config_subentry_id=controller.subentry_id)

        known_addresses: set[int] = set()

        def add_fixture_sensors(
            controller: WACControllerRuntime = controller,
            known_addresses: set[int] = known_addresses,
        ) -> None:
            entities = []
            for address, fixture in (controller.coordinator.data or {}).items():
                if address in known_addresses:
                    continue
                known_addresses.add(address)
                fixture_name = str(fixture.get("name") or f"Fixture {address}")
                identifier = f"{controller.identifier}_fixture_{address}"
                entities.append(
                    WACFixtureDiagnosticSensor(
                        controller, address, identifier, fixture_name
                    )
                )
            if entities:
                async_add_entities(entities, config_subentry_id=controller.subentry_id)

        add_fixture_sensors()
        entry.async_on_unload(controller.coordinator.async_add_listener(add_fixture_sensors))


class WACInstallationStatusSensor(SensorEntity):
    """Report an intentionally empty installation while no controllers are configured."""

    _attr_has_entity_name = False
    _attr_name = "WAC Lighting installation status"
    _attr_icon = "mdi:lan-pending"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = True

    def __init__(self) -> None:
        self._attr_unique_id = "installation_status"

    @property
    def native_value(self) -> str:
        return "No controllers configured"

    @property
    def available(self) -> bool:
        return True


class WACControllerDiagnosticSensor(
    CoordinatorEntity,
    SensorEntity,
):
    """Expose one controller metadata field as a diagnostic sensor."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True

    def __init__(
        self,
        controller: WACControllerRuntime,
        key: str,
        name: str,
        field: str,
    ) -> None:
        super().__init__(controller.coordinator)
        self._field = field
        self._attr_name = name
        self._attr_unique_id = f"{controller.identifier}_{key}"
        self._attr_device_info = {"identifiers": {(DOMAIN, controller.identifier)}}
        if key == "uptime":
            self._attr_native_unit_of_measurement = "s"

    @property
    def native_value(self) -> str | int | float | None:
        """Return the current controller metadata value."""
        value = self.coordinator.device_info.get(self._field)
        return value if isinstance(value, (str, int, float)) else None


class WACControllerConnectionSensor(CoordinatorEntity, SensorEntity):
    """Expose the latest poll result without making the diagnostic unavailable."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_name = "Connection"
    _attr_icon = "mdi:lan-connect"

    def __init__(self, controller: WACControllerRuntime) -> None:
        super().__init__(controller.coordinator)
        self._attr_unique_id = f"{controller.identifier}_connection"
        self._attr_device_info = {"identifiers": {(DOMAIN, controller.identifier)}}

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return "Connected" if self.coordinator.last_update_success else "Unavailable"

    @property
    def icon(self) -> str:
        return "mdi:lan-connect" if self.coordinator.last_update_success else "mdi:lan-disconnect"


class WACFixtureDiagnosticSensor(
    CoordinatorEntity,
    SensorEntity,
):
    """Summarize the reachability and hardware details of one fixture."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_name = "Diagnostics"

    def __init__(
        self,
        controller: WACControllerRuntime,
        address: int,
        fixture_identifier: str,
        fixture_name: str,
    ) -> None:
        super().__init__(controller.coordinator)
        self._address = address
        self._attr_unique_id = f"{fixture_identifier}_diagnostics"
        if ChildDeviceInfo is not None:
            self._attr_device_info = ChildDeviceInfo(
                identifiers={(DOMAIN, fixture_identifier)},
                name=fixture_name,
                parent_device_id=controller.device_id,
            )
        else:
            self._attr_device_info = {
                "identifiers": {(DOMAIN, fixture_identifier)},
                "name": fixture_name,
                "via_device": (DOMAIN, controller.identifier),
            }

    @property
    def _fixture(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._address, {})

    @property
    def native_value(self) -> str:
        """Return the fixture's reported online state."""
        state = self._fixture.get("state") or {}
        online = state.get("online")
        if online is None:
            return "unknown"
        return "online" if online else "offline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose detailed hardware and live-state fields for troubleshooting."""
        fixture = self._fixture
        detail = fixture.get("detail") or {}
        state = fixture.get("state") or {}
        return {
            "fixture_address": self._address,
            "fixture_type": fixture.get("type"),
            "mode": state.get("mode"),
            "color_mode": state.get("colormode"),
            "brightness_level": state.get("level"),
            "requested_mode": state.get("requestedMode"),
            "hardware_model": detail.get("model"),
            "led_driver": detail.get("ledDriver"),
            "fixture_firmware": detail.get("fwVer"),
            "schematic_version": detail.get("schemVer"),
            "pcb_version": detail.get("pcbVer"),
            "bus_version": detail.get("busVer"),
            "rated_current_ma": detail.get("currentOutput"),
            "configured_current_level": detail.get("currentLevel"),
            "device_capabilities": detail.get("devAbility"),
        }
