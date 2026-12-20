"""Diagnostic entities for WAC controllers."""
from __future__ import annotations  # noqa: I001

import re
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo
except ImportError:  # Home Assistant versions before child-device support
    ChildDeviceInfo = None
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # noqa: I001
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CONTROLLERS,
    CONF_LOCATION_ID,
    CONF_MAC,
    DOMAIN,
)
from .coordinator import WACDataUpdateCoordinator


# Keys are normalized before matching, so API spelling/casing variations are
# accepted without losing the original /device response in the connection
# sensor's attributes.
_METADATA_FIELDS: dict[str, tuple[tuple[str, ...], str]] = {
    "signal_strength": (
        ("signalstrength", "signal", "rssi", "wifisignal", "wifirssi",
         "wirelesssignal", "signallevel", "nwkstaterssi"),
        "Signal strength",
    ),
    "firmware_version": (
        ("firmwareversion", "firmwarever", "firmware", "iotmver"),
        "Firmware version",
    ),
    "protocol_version": (
        ("protocolversion", "protocolver", "restver"),
        "Protocol version",
    ),
    "hardware_version": (
        ("hardwareversion", "hardwarever", "hwversion", "panelver", "systemspecificparamspanelver"),
        "Hardware version",
    ),
    "model": (("model", "devicemodel", "hardwaremodel", "systemtype", "builtfor"), "Model"),
    "total_sends": (("totalsendtimesm", "totalsendtimes", "totalsends"), "Total sends"),
    "send_failures": (("sendfailtimes", "sendfailures", "failedsends"), "Send failures"),
    "total_receives": (("totalreceivetimes", "totalreceives"), "Total receives"),
    "api_requests": ((), "API requests"),
    "api_successes": ((), "Successful API requests"),
    "api_errors": ((), "API errors"),
}


def _normalise_key(value: str) -> str:
    """Normalize a metadata key for case- and punctuation-insensitive lookup."""
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _metadata_fields(
    info: dict[str, Any],
    prefix: tuple[str, ...] = (),
    display_prefix: tuple[str, ...] = (),
) -> dict[str, tuple[Any, str]]:
    """Flatten nested API metadata while retaining its original field path."""
    fields: dict[str, tuple[Any, str]] = {}
    for key, value in info.items():
        original_key = str(key)
        normalized_key = _normalise_key(original_key)
        path = (*prefix, normalized_key)
        path_label = ".".join((*display_prefix, original_key))
        if isinstance(value, dict):
            fields.update(_metadata_fields(value, path, (*display_prefix, original_key)))
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            if str(value).strip():
                fields["".join(path)] = (value, path_label)
                fields.setdefault(normalized_key, (value, path_label))
    return fields


def _metadata_value(info: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    """Find a scalar value in a top-level or nested /device response field."""
    fields = _metadata_fields(info)
    for alias in aliases:
        item = fields.get(_normalise_key(alias))
        if item is not None:
            return item[0]
    return None


def _metadata_source_path(
    info: dict[str, Any], aliases: tuple[str, ...]
) -> str | None:
    """Return the original API field path used by a metadata sensor."""
    fields = _metadata_fields(info)
    for alias in aliases:
        item = fields.get(_normalise_key(alias))
        if item is not None:
            return item[1]
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create diagnostic entities for every WAC controller."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    device_registry = dr.async_get(hass)
    location_identifier = (
        DOMAIN, f"location_{entry.data[CONF_LOCATION_ID]}"
    )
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

    entities: list[SensorEntity] = [
        WACLocationConnectivitySensor(coordinator, entry),
        WACLocationControllerErrorsSensor(coordinator, entry),
        WACLocationLastGroupCommandSensor(coordinator, entry),
        WACLocationLastGroupCommandTimeSensor(coordinator, entry),
    ]
    for controller in entry.data[CONF_CONTROLLERS]:
        entities.append(
            WACControllerStatusSensor(
                coordinator, entry, controller, location_device.id
            )
        )
        entities.extend(
            WACControllerMetadataSensor(
                coordinator, entry, controller, location_device.id, field
            )
            for field in _METADATA_FIELDS
        )
    async_add_entities(entities)


class WACLocationDiagnosticSensor(
    CoordinatorEntity[WACDataUpdateCoordinator], SensorEntity
):
    """Base class for diagnostics attached to the logical WAC location."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        location_id = str(entry.data[CONF_LOCATION_ID])
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"location_{location_id}")},
        }
        self._prefix = location_id


class WACLocationConnectivitySensor(WACLocationDiagnosticSensor):
    """Summarize controller connectivity across the location."""

    _attr_name = "Controller connectivity"
    _attr_icon = "mdi:lan-check"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{self._prefix}_controller_connectivity"

    @property
    def native_value(self) -> str:
        statuses = list(self.coordinator.controller_status.values())
        online = sum(status == "online" for status in statuses)
        partial = sum(status == "partial" for status in statuses)
        total = len(statuses)
        if partial:
            return f"{online} online, {partial} partial / {total}"
        return f"{online} / {total} online"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            self.coordinator.controllers[mac].get("device_name") or mac: status
            for mac, status in self.coordinator.controller_status.items()
        }


class WACLocationControllerErrorsSensor(WACLocationDiagnosticSensor):
    """Count controllers with current communication errors."""

    _attr_name = "Controllers with communication errors"
    _attr_icon = "mdi:alert-network"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{self._prefix}_controller_errors"

    @property
    def native_value(self) -> int:
        return sum(bool(error) for error in self.coordinator.controller_errors.values())

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            self.coordinator.controllers[mac].get("device_name") or mac: error
            for mac, error in self.coordinator.controller_errors.items()
            if error
        }


class WACLocationLastGroupCommandSensor(WACLocationDiagnosticSensor):
    """Report the outcome of the most recent cross-controller group command."""

    _attr_name = "Last group command result"
    _attr_icon = "mdi:lightbulb-group"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{self._prefix}_last_group_command_result"

    @property
    def native_value(self) -> str | None:
        return self.coordinator.last_group_command_status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict(self.coordinator.last_group_command_details)


class WACLocationLastGroupCommandTimeSensor(WACLocationDiagnosticSensor):
    """Timestamp of the most recent cross-controller group command."""

    _attr_name = "Last group command"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{self._prefix}_last_group_command_time"
        from homeassistant.components.sensor import SensorDeviceClass
        self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        return self.coordinator.last_group_command_at


class WACControllerEntity(CoordinatorEntity[WACDataUpdateCoordinator], SensorEntity):
    """Base class for entities attached to a WAC controller child device."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        controller: dict[str, Any],
        parent_device_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._mac = controller[CONF_MAC]
        self._controller = controller
        self._attr_unique_id_prefix = (
            f"{entry.data[CONF_LOCATION_ID]}_{self._mac}"
        )
        identifiers = {(DOMAIN, f"controller_{self._mac}")}
        if ChildDeviceInfo is not None:
            self._attr_device_info = ChildDeviceInfo(
                identifiers=identifiers,
                parent_device_id=parent_device_id,
            )
        else:
            self._attr_device_info = {
                "identifiers": identifiers,
                "via_device": (DOMAIN, f"location_{entry.data[CONF_LOCATION_ID]}"),
            }


class WACControllerStatusSensor(WACControllerEntity):
    """Expose controller connection status and the complete /device response."""

    _attr_icon = "mdi:lan-connect"
    _attr_name = "Connection"

    def __init__(self, coordinator, entry, controller, parent_device_id) -> None:
        super().__init__(coordinator, entry, controller, parent_device_id)
        self._attr_unique_id = f"{self._attr_unique_id_prefix}_connection"

    @property
    def native_value(self) -> str:
        """Return the aggregated result of the latest inventory or polling cycle."""
        return self.coordinator.controller_status.get(self._mac, "unknown")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose useful connection details and all metadata reported by /device."""
        return {
            "mac_address": self._mac,
            "ip_address": self._controller["host"],
            "status": self.coordinator.controller_status.get(self._mac, "unknown"),
            "last_error": self.coordinator.controller_errors.get(self._mac),
            "device_info": self.coordinator.controller_info.get(self._mac, {}),
            "api_requests": self.coordinator.apis[self._mac].request_count,
            "api_successes": self.coordinator.apis[self._mac].request_successes,
            "api_errors": self.coordinator.apis[self._mac].request_errors,
            "last_api_error": self.coordinator.apis[self._mac].last_error,
        }


class WACControllerMetadataSensor(WACControllerEntity):
    """Expose one controller metadata field as a diagnostic sensor."""

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        controller: dict[str, Any],
        parent_device_id: str,
        field: str,
    ) -> None:
        super().__init__(coordinator, entry, controller, parent_device_id)
        self._field = field
        self._aliases, self._attr_name = _METADATA_FIELDS[field]
        self._attr_unique_id = f"{self._attr_unique_id_prefix}_{field}"
        self._attr_icon = {
            "signal_strength": "mdi:wifi",
            "firmware_version": "mdi:chip",
            "protocol_version": "mdi:code-braces",
            "hardware_version": "mdi:memory",
            "model": "mdi:devices",
            "total_sends": "mdi:upload-network",
            "send_failures": "mdi:alert-network",
            "total_receives": "mdi:download-network",
            "api_requests": "mdi:api",
            "api_successes": "mdi:check-network",
            "api_errors": "mdi:alert-circle",
        }[field]

    @property
    def native_value(self) -> str | int | float | None:
        """Return the matching field from /device, with config-flow fallback."""
        api = self.coordinator.apis[self._mac]
        api_counters = {
            "api_requests": api.request_count,
            "api_successes": api.request_successes,
            "api_errors": api.request_errors,
        }
        if self._field in api_counters:
            return api_counters[self._field]
        value = _metadata_value(
            self.coordinator.controller_info.get(self._mac, {}), self._aliases
        )
        if value is not None:
            return value
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the original API field name and controller MAC."""
        info = self.coordinator.controller_info.get(self._mac, {})
        return {
            "mac_address": self._mac,
            "api_field": _metadata_source_path(info, self._aliases),
        }
