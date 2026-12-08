"""WAC fixture light entities."""
from __future__ import annotations
import logging
from typing import Any
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN, ATTR_RGB_COLOR, ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_MAC, DOMAIN
from .coordinator import WACDataUpdateCoordinator
_LOGGER = logging.getLogger(__name__)
TYPE_SINGLE_COLOR = 0
TYPE_TUNABLE_WHITE = 1
TYPE_RGBW = 2
TYPE_MOTORIZED_TRACKHEAD = 3
TYPE_ELV_SINGLE_COLOR = 6
TYPE_LOW_POWER_DECORATIVE = 14
TYPE_HIGH_POWER_DECORATIVE = 15
DIMMABLE_TYPES = {TYPE_SINGLE_COLOR, TYPE_MOTORIZED_TRACKHEAD, TYPE_ELV_SINGLE_COLOR}
TUNABLE_WHITE_TYPES = {TYPE_TUNABLE_WHITE, TYPE_LOW_POWER_DECORATIVE, TYPE_HIGH_POWER_DECORATIVE}
SUPPORTED_LIGHT_TYPES = DIMMABLE_TYPES | TUNABLE_WHITE_TYPES | {TYPE_RGBW}
DEFAULT_MIN_KELVIN = 2000
DEFAULT_RGBW_MIN_KELVIN = 2700
DEFAULT_MAX_KELVIN = 6500

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Create one HA light for every supported WAC light fixture."""
    coordinator: WACDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_addresses: set[int] = set()
    known_group_addresses: set[int] = set()

    def add_new_fixtures() -> None:
        """Add entities for fixtures discovered during later refreshes."""
        new_entities = []
        for address, fixture in coordinator.data.items():
            if address in known_addresses:
                continue
            known_addresses.add(address)
            if fixture.get("type") not in SUPPORTED_LIGHT_TYPES:
                _LOGGER.debug(
                    "Skipping WAC fixture %s with non-light or unsupported type %s",
                    address,
                    fixture.get("type"),
                )
                continue
            new_entities.append(WACFixtureLight(coordinator, entry, address, fixture))
        if new_entities:
            async_add_entities(new_entities)

        new_groups = []
        for address, group in coordinator.groups.items():
            if address in known_group_addresses:
                continue
            known_group_addresses.add(address)
            members = [
                member for member in group.get("fixture", [])
                if member in coordinator.data
                and coordinator.data[member].get("type") in SUPPORTED_LIGHT_TYPES
            ]
            if not members:
                _LOGGER.debug("Skipping WAC group %s because it has no supported light fixtures", address)
                continue
            new_groups.append(WACGroupLight(coordinator, entry, address, group, members))
        if new_groups:
            async_add_entities(new_groups)

    add_new_fixtures()
    entry.async_on_unload(coordinator.async_add_listener(add_new_fixtures))

class WACFixtureLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A WAC light fixture exposed as a Home Assistant light."""
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: WACDataUpdateCoordinator, entry: ConfigEntry, address: int, fixture: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self._address = address
        self._fixture_type = int(fixture["type"])
        self._fixture_name = str(fixture.get("name") or f"Fixture {address}")
        device_identifier = entry.data.get(CONF_MAC) or f"manual-{entry.data['host'].casefold()}-{entry.data['port']}"
        self._attr_unique_id = f"{device_identifier}_{address}"
        self._attr_device_info = {"identifiers": {(DOMAIN, device_identifier)}, "name": entry.title, "manufacturer": "WAC Lighting", "model": "ColorScaping Transformer"}
        detail = fixture.get("detail") or {}
        reported_min = self._valid_kelvin(detail.get("minColorTemp"))
        reported_max = self._valid_kelvin(detail.get("maxColorTemp"))
        self._min_kelvin = reported_min or DEFAULT_MIN_KELVIN
        self._max_kelvin = reported_max or DEFAULT_MAX_KELVIN
        if self._min_kelvin >= self._max_kelvin:
            self._min_kelvin, self._max_kelvin = DEFAULT_MIN_KELVIN, DEFAULT_MAX_KELVIN
        # Home Assistant treats supported color modes as alternatives. BRIGHTNESS
        # is only valid by itself; color-capable lights expose their color modes
        # without also listing BRIGHTNESS.
        if self._fixture_type in TUNABLE_WHITE_TYPES:
            modes = {ColorMode.COLOR_TEMP}
        elif self._fixture_type == TYPE_RGBW:
            modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
            self._min_kelvin = reported_min or DEFAULT_RGBW_MIN_KELVIN
            self._max_kelvin = reported_max or DEFAULT_MAX_KELVIN
            if self._min_kelvin >= self._max_kelvin:
                self._min_kelvin, self._max_kelvin = DEFAULT_RGBW_MIN_KELVIN, DEFAULT_MAX_KELVIN
        else:
            modes = {ColorMode.BRIGHTNESS}
        self._attr_supported_color_modes = modes
        if ColorMode.COLOR_TEMP in modes:
            self._attr_min_color_temp_kelvin = self._min_kelvin
            self._attr_max_color_temp_kelvin = self._max_kelvin

    @staticmethod
    def _valid_kelvin(value: Any) -> int | None:
        """Return a plausible Kelvin value."""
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
        return self.coordinator.data.get(self._address, {})

    @property
    def _state(self) -> dict[str, Any]:
        return self._fixture.get("state") or {}

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._address in self.coordinator.data
            and self._state.get("online", True) is not False
        )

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
    def color_mode(self) -> ColorMode:
        if not self.is_on:
            return None
        current = str(self._state.get("colormode", "")).upper()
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
            return (int(self._state["red"]), int(self._state["green"]), int(self._state["blue"]))
        except (KeyError, TypeError, ValueError):
            return None

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return color temperature from Kelvin or the tunable-white step index."""
        reported = self._valid_kelvin(self._state.get("mixColorTemp"))
        if reported is not None:
            return reported
        step = self._state.get("colorTempLevel")
        if self._fixture_type in TUNABLE_WHITE_TYPES and step is not None:
            try:
                step_index = max(1, min(7, int(step)))
            except (TypeError, ValueError):
                return None
            return round(self._min_kelvin + (step_index - 1) * (self._max_kelvin - self._min_kelvin) / 6)
        return None

    async def _async_control(self, state: dict[str, Any]) -> None:
        await self.coordinator.async_control_fixture(self._address, state)

    async def async_turn_on(self, **kwargs: Any) -> None:
        state: dict[str, Any] = {"status": True}
        if ATTR_BRIGHTNESS in kwargs:
            state["level"] = round(kwargs[ATTR_BRIGHTNESS] * 10000 / 255)
        if ATTR_RGB_COLOR in kwargs and self._fixture_type == TYPE_RGBW:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            state.update({"red": red, "green": green, "blue": blue, "requestedMode": 2})
        if ATTR_COLOR_TEMP_KELVIN in kwargs and ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            requested_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            if self._fixture_type in TUNABLE_WHITE_TYPES:
                step = round(1 + 6 * (requested_kelvin - self._min_kelvin) / (self._max_kelvin - self._min_kelvin))
                state["colorTempLevel"] = max(1, min(7, step))
            else:
                # RGBW fixtures accept mixColorTemp only when RGB is white.
                state.update({
                    "red": 255,
                    "green": 255,
                    "blue": 255,
                    "mixColorTemp": requested_kelvin,
                    "requestedMode": 1,
                })
        await self._async_control(state)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_control({"status": False})


class WACGroupLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A WAC lighting group controlled through the transformer's group API."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_icon = "mdi:lightbulb-group"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        entry: ConfigEntry,
        address: int,
        group: dict[str, Any],
        members: list[int],
    ) -> None:
        super().__init__(coordinator)
        self._address = address
        self._group_name = str(group.get("name") or f"Lighting group {address}")
        self._members = members
        device_identifier = entry.data.get(CONF_MAC) or f"manual-{entry.data['host'].casefold()}-{entry.data['port']}"
        self._attr_unique_id = f"{device_identifier}_group_{address}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, device_identifier)},
        }

        member_fixtures = [
            coordinator.data[member]
            for member in members
            if member in coordinator.data
        ]
        member_types = {fixture.get("type") for fixture in member_fixtures}
        # Groups expose the union of their members' color capabilities.
        # BRIGHTNESS is only a standalone mode in Home Assistant, not an
        # additional mode alongside RGB or color temperature.
        modes = set()
        if member_types & (TUNABLE_WHITE_TYPES | {TYPE_RGBW}):
            modes.add(ColorMode.COLOR_TEMP)
        if TYPE_RGBW in member_types:
            modes.add(ColorMode.RGB)
        if not modes:
            modes.add(ColorMode.BRIGHTNESS)
        self._attr_supported_color_modes = modes

        if ColorMode.COLOR_TEMP in modes:
            kelvin_ranges = [
                self._fixture_kelvin_range(fixture)
                for fixture in member_fixtures
                if fixture.get("type") in TUNABLE_WHITE_TYPES | {TYPE_RGBW}
            ]
            self._attr_min_color_temp_kelvin = min(item[0] for item in kelvin_ranges)
            self._attr_max_color_temp_kelvin = max(item[1] for item in kelvin_ranges)

    @staticmethod
    def _fixture_kelvin_range(fixture: dict[str, Any]) -> tuple[int, int]:
        """Return a fixture's usable color-temperature range."""
        detail = fixture.get("detail") or {}
        fixture_type = fixture.get("type")
        default_min = DEFAULT_RGBW_MIN_KELVIN if fixture_type == TYPE_RGBW else DEFAULT_MIN_KELVIN
        minimum = WACFixtureLight._valid_kelvin(detail.get("minColorTemp")) or default_min
        maximum = WACFixtureLight._valid_kelvin(detail.get("maxColorTemp")) or DEFAULT_MAX_KELVIN
        if minimum >= maximum:
            return default_min, DEFAULT_MAX_KELVIN
        return minimum, maximum

    @property
    def name(self) -> str:
        return self._group_name

    @property
    def _member_fixtures(self) -> list[dict[str, Any]]:
        return [
            self.coordinator.data[address]
            for address in self._members
            if address in self.coordinator.data
        ]

    @property
    def _member_states(self) -> list[dict[str, Any]]:
        return [fixture.get("state") or {} for fixture in self._member_fixtures]

    @property
    def available(self) -> bool:
        return super().available and any(
            fixture.get("state", {}).get("online", True) is not False
            for fixture in self._member_fixtures
        )

    @property
    def is_on(self) -> bool:
        return any(state.get("status") is True for state in self._member_states)

    @property
    def brightness(self) -> int | None:
        levels = [
            max(0, min(10000, int(state["level"])))
            for state in self._member_states
            if state.get("level") is not None
        ]
        if not levels:
            return None
        return round(sum(levels) / len(levels) * 255 / 10000)

    @property
    def color_mode(self) -> ColorMode | None:
        if not self.is_on:
            return None
        current_modes = {
            str(state.get("colormode", "")).upper()
            for state in self._member_states
        }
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
            if not state.get("status") or str(state.get("colormode", "")).upper() != "RGB":
                continue
            try:
                colors.append(tuple(max(0, min(255, int(state[key]))) for key in ("red", "green", "blue")))
            except (KeyError, TypeError, ValueError):
                continue
        if not colors:
            return None
        return tuple(round(sum(color[index] for color in colors) / len(colors)) for index in range(3))

    @property
    def color_temp_kelvin(self) -> int | None:
        temperatures = []
        for fixture in self._member_fixtures:
            fixture_type = fixture.get("type")
            if fixture_type not in TUNABLE_WHITE_TYPES | {TYPE_RGBW}:
                continue
            state = fixture.get("state") or {}
            if not state.get("status") or str(state.get("colormode", "")).upper() != "CCT":
                continue
            reported = WACFixtureLight._valid_kelvin(state.get("mixColorTemp"))
            if reported is not None:
                temperatures.append(reported)
                continue
            step = state.get("colorTempLevel")
            if fixture_type in TUNABLE_WHITE_TYPES and step is not None:
                minimum, maximum = self._fixture_kelvin_range(fixture)
                try:
                    step_index = max(1, min(7, int(step)))
                except (TypeError, ValueError):
                    continue
                temperatures.append(round(minimum + (step_index - 1) * (maximum - minimum) / 6))
        if not temperatures:
            return None
        return round(sum(temperatures) / len(temperatures))

    async def async_turn_on(self, **kwargs: Any) -> None:
        state: dict[str, Any] = {"status": True}
        if ATTR_BRIGHTNESS in kwargs:
            state["level"] = round(kwargs[ATTR_BRIGHTNESS] * 10000 / 255)
        if ATTR_RGB_COLOR in kwargs and ColorMode.RGB in self._attr_supported_color_modes:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            state.update({"red": red, "green": green, "blue": blue, "requestedMode": 2})
        if ATTR_COLOR_TEMP_KELVIN in kwargs and ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            requested_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            # The group API accepts the union of member control fields. Send both
            # tunable-white's step and RGBW's white/mixColorTemp representation
            # when the group contains both fixture families.
            tunable_members = [
                fixture for fixture in self._member_fixtures
                if fixture.get("type") in TUNABLE_WHITE_TYPES
            ]
            rgbw_members = [
                fixture for fixture in self._member_fixtures
                if fixture.get("type") == TYPE_RGBW
            ]
            if tunable_members:
                ranges = [self._fixture_kelvin_range(fixture) for fixture in tunable_members]
                minimum = min(item[0] for item in ranges)
                maximum = max(item[1] for item in ranges)
                step = round(1 + 6 * (requested_kelvin - minimum) / (maximum - minimum))
                state["colorTempLevel"] = max(1, min(7, step))
            if rgbw_members:
                state.update({
                    "red": 255,
                    "green": 255,
                    "blue": 255,
                    "mixColorTemp": requested_kelvin,
                    "requestedMode": 1,
                })
        await self.coordinator.async_control_group(self._address, state)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_control_group(self._address, {"status": False})
