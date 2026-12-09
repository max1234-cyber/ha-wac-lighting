"""WAC fixture and location-wide group light entities."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_LOCATION_ID, DOMAIN
from .coordinator import FixtureKey, WACDataUpdateCoordinator

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo
except ImportError:  # Home Assistant versions before child-device support
    ChildDeviceInfo = None

_LOGGER = logging.getLogger(__name__)

TYPE_SINGLE_COLOR = 0
TYPE_TUNABLE_WHITE = 1
TYPE_RGBW = 2
TYPE_MOTORIZED_TRACKHEAD = 3
TYPE_ELV_SINGLE_COLOR = 6
TYPE_LOW_POWER_DECORATIVE = 14
TYPE_HIGH_POWER_DECORATIVE = 15
DIMMABLE_TYPES = {TYPE_SINGLE_COLOR, TYPE_MOTORIZED_TRACKHEAD, TYPE_ELV_SINGLE_COLOR}
TUNABLE_WHITE_TYPES = {
    TYPE_TUNABLE_WHITE, TYPE_LOW_POWER_DECORATIVE, TYPE_HIGH_POWER_DECORATIVE
}
SUPPORTED_LIGHT_TYPES = DIMMABLE_TYPES | TUNABLE_WHITE_TYPES | {TYPE_RGBW}
DEFAULT_MIN_KELVIN = 2000
DEFAULT_RGBW_MIN_KELVIN = 2700
DEFAULT_MAX_KELVIN = 6500


def _state_color_mode(state: dict[str, Any]) -> str | None:
    """Resolve color mode, including partial states returned by automation actions."""
    reported = str(state.get("colormode", "")).upper()
    if reported in {"RGB", "CCT"}:
        return reported
    requested = str(state.get("requestedMode", ""))
    if requested == "2":
        return "RGB"
    if requested == "1":
        return "CCT"
    if state.get("mixColorTemp") is not None or state.get("colorTempLevel") is not None:
        return "CCT"
    if all(state.get(key) is not None for key in ("red", "green", "blue")):
        return "RGB"
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create all fixture and location-wide group lights."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    fixture_entities: dict[FixtureKey, WACFixtureLight] = {}
    group_entities: dict[int, WACGroupLight] = {}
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
        _LOGGER.error(
            "Cannot create WAC fixture entities: location device %s is missing",
            location_id,
        )
        return

    def supported_group_members(group: dict[str, Any]) -> list[FixtureKey]:
        return [
            key for key in group.get("members", [])
            if key in coordinator.data
            and coordinator.data[key].get("type") in SUPPORTED_LIGHT_TYPES
        ]

    def prune_stale_registry_entities() -> None:
        # On setup/reload, remove stale entity-registry entries only when all
        # controllers returned a complete inventory. If a controller is
        # unreachable, keep its existing entities for the next successful scan.
        if any(coordinator.controller_errors.values()):
            return
        valid_ids = {
            f"{location_id}_{mac}_{address}"
            for mac, address in coordinator.data
            if coordinator.data[(mac, address)].get("type") in SUPPORTED_LIGHT_TYPES
        }
        valid_ids.update(
            f"{location_id}_group_{address}"
            for address, group in coordinator.groups.items()
            if supported_group_members(group)
        )
        registry = er.async_get(hass)
        for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                registered.domain == "light"
                and registered.unique_id.startswith(f"{location_id}_")
                and registered.unique_id not in valid_ids
            ):
                registry.async_remove(registered.entity_id)

    def remove_entity(entity: LightEntity) -> None:
        """Remove an entity and its registry entry after inventory reconciliation."""
        hass.async_create_task(entity.async_remove(force_remove=True))

    def add_new_entities() -> None:
        new_entities: list[LightEntity] = []
        current_fixtures = {
            key for key, fixture in coordinator.data.items()
            if fixture.get("type") in SUPPORTED_LIGHT_TYPES
        }
        for key in set(fixture_entities) - current_fixtures:
            remove_entity(fixture_entities.pop(key))
        for key in current_fixtures:
            if key not in fixture_entities:
                fixture_entities[key] = WACFixtureLight(
                    coordinator, entry, key, coordinator.data[key],
                    location_device.id,
                )
                new_entities.append(fixture_entities[key])
            else:
                fixture_entities[key].update_fixture(coordinator.data[key])

        current_groups = {
            address: (group, supported_group_members(group))
            for address, group in coordinator.groups.items()
        }
        current_groups = {
            address: (group, members)
            for address, (group, members) in current_groups.items()
            if members
        }
        for address in set(group_entities) - set(current_groups):
            remove_entity(group_entities.pop(address))
        for address, (group, members) in current_groups.items():
            if address in group_entities:
                group_entities[address].update_group(group, members)
            else:
                entity = WACGroupLight(coordinator, entry, address, group, members)
                group_entities[address] = entity
                new_entities.append(entity)

        if new_entities:
            async_add_entities(new_entities)

    prune_stale_registry_entities()
    add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))


class WACFixtureLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A fixture light attached to its physical WAC controller device."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        key: FixtureKey,
        fixture: dict[str, Any],
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._mac, self._address = key
        self._fixture_type = 0
        self._fixture_name = f"Fixture {self._address}"
        self._fixture_detail: dict[str, Any] = {}
        location_id = str(entry.data[CONF_LOCATION_ID])
        self._attr_unique_id = f"{location_id}_{self._mac}_{self._address}"
        identifiers = {(DOMAIN, f"controller_{self._mac}")}
        if ChildDeviceInfo is not None and parent_device_id is not None:
            # Fixture entities must register against the controller as a
            # child device, not try to recreate it as a standalone device.
            self._attr_device_info = ChildDeviceInfo(
                identifiers=identifiers,
                parent_device_id=parent_device_id,
            )
        else:
            # Older Home Assistant versions model controllers via the
            # location device instead of using child-device support.
            self._attr_device_info = {
                "identifiers": identifiers,
                "via_device": (DOMAIN, f"location_{location_id}"),
            }
        self._set_fixture_metadata(fixture)

    def _set_fixture_metadata(self, fixture: dict[str, Any]) -> None:
        """Apply the latest fixture name, type and color capabilities."""
        self._fixture_type = int(fixture.get("type", self._fixture_type))
        if fixture.get("name"):
            self._fixture_name = str(fixture["name"])
        if "detail" in fixture:
            self._fixture_detail = fixture.get("detail") or {}
        reported_min = self._valid_kelvin(self._fixture_detail.get("minColorTemp"))
        reported_max = self._valid_kelvin(self._fixture_detail.get("maxColorTemp"))
        default_min = (
            DEFAULT_RGBW_MIN_KELVIN
            if self._fixture_type == TYPE_RGBW
            else DEFAULT_MIN_KELVIN
        )
        self._min_kelvin = reported_min or default_min
        self._max_kelvin = reported_max or DEFAULT_MAX_KELVIN
        if self._min_kelvin >= self._max_kelvin:
            self._min_kelvin, self._max_kelvin = default_min, DEFAULT_MAX_KELVIN

        if self._fixture_type in TUNABLE_WHITE_TYPES:
            modes = {ColorMode.COLOR_TEMP}
        elif self._fixture_type == TYPE_RGBW:
            modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
        else:
            modes = {ColorMode.BRIGHTNESS}
        self._attr_supported_color_modes = modes
        if ColorMode.COLOR_TEMP in modes:
            self._attr_min_color_temp_kelvin = self._min_kelvin
            self._attr_max_color_temp_kelvin = self._max_kelvin
        else:
            self._attr_min_color_temp_kelvin = None
            self._attr_max_color_temp_kelvin = None

    def update_fixture(self, fixture: dict[str, Any]) -> None:
        """Refresh fixture metadata from a complete inventory response."""
        previous = (
            self._fixture_name,
            self._fixture_type,
            self._fixture_detail,
            self._attr_supported_color_modes,
            self._attr_min_color_temp_kelvin,
            self._attr_max_color_temp_kelvin,
        )
        self._set_fixture_metadata(fixture)
        current = (
            self._fixture_name,
            self._fixture_type,
            self._fixture_detail,
            self._attr_supported_color_modes,
            self._attr_min_color_temp_kelvin,
            self._attr_max_color_temp_kelvin,
        )
        if current != previous:
            self.async_write_ha_state()

    @staticmethod
    def _valid_kelvin(value: Any) -> int | None:
        try:
            kelvin = int(value)
        except (TypeError, ValueError):
            return None
        return kelvin if 1000 <= kelvin <= 20000 else None

    @property
    def name(self) -> str:
        return self._fixture_name

    @property
    def _fixture(self) -> dict[str, Any]:
        return self.coordinator.data.get(self._key, {})

    @property
    def _state(self) -> dict[str, Any]:
        return self._fixture.get("state") or {}

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._key in self.coordinator.data
            and self._state.get("online", True) is not False
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"controller_mac": self._mac, "fixture_address": self._address}

    @property
    def is_on(self) -> bool | None:
        return self._state.get("status")

    @property
    def brightness(self) -> int | None:
        level = self._state.get("level")
        if level is None:
            return None
        return round(max(0, min(10000, int(level))) * 255 / 10000)

    @property
    def color_mode(self) -> ColorMode | None:
        if not self.is_on:
            return None
        current = _state_color_mode(self._state)
        if current == "RGB" and ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        if current == "CCT" and ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        return ColorMode.BRIGHTNESS

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        if self._fixture_type != TYPE_RGBW:
            return None
        try:
            return tuple(int(self._state[key]) for key in ("red", "green", "blue"))
        except (KeyError, TypeError, ValueError):
            return None

    @property
    def color_temp_kelvin(self) -> int | None:
        reported = self._valid_kelvin(self._state.get("mixColorTemp"))
        if reported is not None:
            return reported
        step = self._state.get("colorTempLevel")
        if self._fixture_type in TUNABLE_WHITE_TYPES and step is not None:
            try:
                step_index = max(1, min(7, int(step)))
            except (TypeError, ValueError):
                return None
            return round(
                self._min_kelvin
                + (step_index - 1) * (self._max_kelvin - self._min_kelvin) / 6
            )
        return None

    async def _async_control(self, state: dict[str, Any]) -> None:
        await self.coordinator.async_control_fixture(self._mac, self._address, state)

    async def async_turn_on(self, **kwargs: Any) -> None:
        state: dict[str, Any] = {"status": True}
        if ATTR_BRIGHTNESS in kwargs:
            state["level"] = round(kwargs[ATTR_BRIGHTNESS] * 10000 / 255)
        if ATTR_RGB_COLOR in kwargs and self._fixture_type == TYPE_RGBW:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            state.update({"red": red, "green": green, "blue": blue, "requestedMode": 2})
        if (
            ATTR_COLOR_TEMP_KELVIN in kwargs
            and ColorMode.COLOR_TEMP in self._attr_supported_color_modes
        ):
            requested_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            if self._fixture_type in TUNABLE_WHITE_TYPES:
                step = round(
                    1 + 6 * (requested_kelvin - self._min_kelvin)
                    / (self._max_kelvin - self._min_kelvin)
                )
                state["colorTempLevel"] = max(1, min(7, step))
            else:
                state.update({
                    "red": 255, "green": 255, "blue": 255,
                    "mixColorTemp": requested_kelvin, "requestedMode": 1,
                })
        await self._async_control(state)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_control({"status": False})


class WACGroupLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A WAC group merged across all controllers in one location."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_icon = "mdi:lightbulb-group"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        address: int,
        group: dict[str, Any],
        members: list[FixtureKey],
    ) -> None:
        super().__init__(coordinator)
        self._address = address
        self._group_name = str(group.get("name") or f"Lighting group {address}")
        self._members = members
        location_id = str(entry.data[CONF_LOCATION_ID])
        self._attr_unique_id = f"{location_id}_group_{address}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"location_{location_id}")},
        }
        self._set_group_capabilities()

    def _set_group_capabilities(self) -> None:
        """Recalculate supported modes from the group's current membership."""
        member_fixtures = self._member_fixtures
        member_types = {fixture.get("type") for fixture in member_fixtures}
        modes: set[ColorMode] = set()
        if member_types & (TUNABLE_WHITE_TYPES | {TYPE_RGBW}):
            modes.add(ColorMode.COLOR_TEMP)
        if TYPE_RGBW in member_types:
            modes.add(ColorMode.RGB)
        if not modes:
            modes.add(ColorMode.BRIGHTNESS)
        self._attr_supported_color_modes = modes
        if ColorMode.COLOR_TEMP in modes:
            ranges = [
                self._fixture_kelvin_range(fixture)
                for fixture in member_fixtures
                if fixture.get("type") in TUNABLE_WHITE_TYPES | {TYPE_RGBW}
            ]
            self._attr_min_color_temp_kelvin = min(item[0] for item in ranges)
            self._attr_max_color_temp_kelvin = max(item[1] for item in ranges)
        else:
            self._attr_min_color_temp_kelvin = None
            self._attr_max_color_temp_kelvin = None

    def update_group(
        self, group: dict[str, Any], members: list[FixtureKey]
    ) -> None:
        """Refresh this entity from the latest location-wide group inventory."""
        previous = (
            self._group_name,
            self._members,
            self._attr_supported_color_modes,
            self._attr_min_color_temp_kelvin,
            self._attr_max_color_temp_kelvin,
        )
        self._group_name = str(group.get("name") or f"Lighting group {self._address}")
        self._members = members
        self._set_group_capabilities()
        current = (
            self._group_name,
            self._members,
            self._attr_supported_color_modes,
            self._attr_min_color_temp_kelvin,
            self._attr_max_color_temp_kelvin,
        )
        if current != previous:
            self.async_write_ha_state()

    @staticmethod
    def _fixture_kelvin_range(fixture: dict[str, Any]) -> tuple[int, int]:
        detail = fixture.get("detail") or {}
        fixture_type = fixture.get("type")
        default_min = DEFAULT_RGBW_MIN_KELVIN if fixture_type == TYPE_RGBW else DEFAULT_MIN_KELVIN
        minimum = WACFixtureLight._valid_kelvin(detail.get("minColorTemp")) or default_min
        maximum = WACFixtureLight._valid_kelvin(detail.get("maxColorTemp")) or DEFAULT_MAX_KELVIN
        return (default_min, DEFAULT_MAX_KELVIN) if minimum >= maximum else (minimum, maximum)

    @property
    def name(self) -> str:
        return self._group_name

    @property
    def _member_fixtures(self) -> list[dict[str, Any]]:
        return [self.coordinator.data[key] for key in self._members if key in self.coordinator.data]

    @property
    def _member_states(self) -> list[dict[str, Any]]:
        return [fixture.get("state") or {} for fixture in self._member_fixtures]

    @property
    def available(self) -> bool:
        return super().available and any(
            state.get("online", True) is not False for state in self._member_states
        )

    @property
    def is_on(self) -> bool:
        return any(state.get("status") is True for state in self._member_states)

    @property
    def brightness(self) -> int | None:
        levels = [
            max(0, min(10000, int(state["level"])))
            for state in self._member_states if state.get("level") is not None
        ]
        return round(sum(levels) / len(levels) * 255 / 10000) if levels else None

    @property
    def color_mode(self) -> ColorMode | None:
        if not self.is_on:
            return None
        current_modes = {_state_color_mode(state) for state in self._member_states}
        if "RGB" in current_modes and ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        if "CCT" in current_modes and ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        return ColorMode.BRIGHTNESS

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        colors = []
        for fixture in self._member_fixtures:
            if fixture.get("type") != TYPE_RGBW:
                continue
            state = fixture.get("state") or {}
            if not state.get("status") or _state_color_mode(state) != "RGB":
                continue
            try:
                colors.append(tuple(int(state[key]) for key in ("red", "green", "blue")))
            except (KeyError, TypeError, ValueError):
                continue
        if not colors:
            return None
        return tuple(round(sum(color[i] for color in colors) / len(colors)) for i in range(3))

    @property
    def color_temp_kelvin(self) -> int | None:
        temperatures = []
        for fixture in self._member_fixtures:
            fixture_type = fixture.get("type")
            if fixture_type not in TUNABLE_WHITE_TYPES | {TYPE_RGBW}:
                continue
            state = fixture.get("state") or {}
            if not state.get("status") or _state_color_mode(state) != "CCT":
                continue
            reported = WACFixtureLight._valid_kelvin(state.get("mixColorTemp"))
            if reported is not None:
                temperatures.append(reported)
            elif fixture_type in TUNABLE_WHITE_TYPES and state.get("colorTempLevel") is not None:
                minimum, maximum = self._fixture_kelvin_range(fixture)
                try:
                    step = max(1, min(7, int(state["colorTempLevel"])))
                except (TypeError, ValueError):
                    continue
                temperatures.append(round(minimum + (step - 1) * (maximum - minimum) / 6))
        return round(sum(temperatures) / len(temperatures)) if temperatures else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        state: dict[str, Any] = {"status": True}
        if ATTR_BRIGHTNESS in kwargs:
            state["level"] = round(kwargs[ATTR_BRIGHTNESS] * 10000 / 255)
        if ATTR_RGB_COLOR in kwargs and ColorMode.RGB in self._attr_supported_color_modes:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            state.update({"red": red, "green": green, "blue": blue, "requestedMode": 2})
        if (
            ATTR_COLOR_TEMP_KELVIN in kwargs
            and ColorMode.COLOR_TEMP in self._attr_supported_color_modes
        ):
            kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            tunable = [
                item for item in self._member_fixtures
                if item.get("type") in TUNABLE_WHITE_TYPES
            ]
            rgbw = [item for item in self._member_fixtures if item.get("type") == TYPE_RGBW]
            if tunable:
                ranges = [self._fixture_kelvin_range(item) for item in tunable]
                minimum = min(item[0] for item in ranges)
                maximum = max(item[1] for item in ranges)
                step = round(1 + 6 * (kelvin - minimum) / (maximum - minimum))
                state["colorTempLevel"] = max(1, min(7, step))
            if rgbw:
                state.update({
                    "red": 255, "green": 255, "blue": 255,
                    "mixColorTemp": kelvin, "requestedMode": 1,
                })
        await self.coordinator.async_control_group(self._address, state)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_control_group(self._address, {"status": False})
