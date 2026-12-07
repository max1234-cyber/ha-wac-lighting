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
        self._attr_unique_id = f"{entry.data[CONF_MAC]}_{address}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.data[CONF_MAC])}, "name": entry.title, "manufacturer": "WAC Lighting", "model": "ColorScaping Transformer"}
        detail = fixture.get("detail") or {}
        reported_min = self._valid_kelvin(detail.get("minColorTemp"))
        reported_max = self._valid_kelvin(detail.get("maxColorTemp"))
        self._min_kelvin = reported_min or DEFAULT_MIN_KELVIN
        self._max_kelvin = reported_max or DEFAULT_MAX_KELVIN
        if self._min_kelvin >= self._max_kelvin:
            self._min_kelvin, self._max_kelvin = DEFAULT_MIN_KELVIN, DEFAULT_MAX_KELVIN
        modes = {ColorMode.BRIGHTNESS}
        if self._fixture_type in TUNABLE_WHITE_TYPES:
            modes.add(ColorMode.COLOR_TEMP)
        elif self._fixture_type == TYPE_RGBW:
            modes.add(ColorMode.RGB)
            modes.add(ColorMode.COLOR_TEMP)
            self._min_kelvin = reported_min or DEFAULT_RGBW_MIN_KELVIN
            self._max_kelvin = reported_max or DEFAULT_MAX_KELVIN
            if self._min_kelvin >= self._max_kelvin:
                self._min_kelvin, self._max_kelvin = DEFAULT_RGBW_MIN_KELVIN, DEFAULT_MAX_KELVIN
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
