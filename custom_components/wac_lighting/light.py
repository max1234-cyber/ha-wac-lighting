"""WAC fixture light entities."""
from __future__ import annotations

import asyncio
import hashlib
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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, INSTALLATION_DEVICE_IDENTIFIER, MANUFACTURER
from .coordinator import WACDataUpdateCoordinator
from .runtime import WACControllerRuntime, WACInstallationRuntime

ChildDeviceInfo = getattr(device_registry, "ChildDeviceInfo", None)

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

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create fixture, native-group, and installation-wide group lights."""
    installation: WACInstallationRuntime = hass.data[DOMAIN][entry.entry_id]
    merged_group_entities: dict[str, WACInstallationGroupLight] = {}

    def add_installation_groups() -> None:
        """Add a cross-controller group when all members become discoverable."""
        merged_members: dict[str, dict[str, Any]] = {}
        merged_names: dict[str, str] = {}
        for controller in installation.controllers:
            coordinator = controller.coordinator
            for group in coordinator.groups.values():
                group_name = str(group.get("name") or f"Lighting group {group.get('addr')}")
                key = " ".join(group_name.casefold().split())
                merged_names.setdefault(key, group_name)
                members = merged_members.setdefault(key, {})
                for address in group.get("fixture", []):
                    fixture = (coordinator.data or {}).get(address)
                    if fixture and fixture.get("type") in SUPPORTED_LIGHT_TYPES:
                        members[(controller.identifier, int(address))] = {
                            "controller": controller,
                            "address": int(address),
                        }

        new_entities = []
        for key, members in merged_members.items():
            controller_ids = {item["controller"].identifier for item in members.values()}
            if key in merged_group_entities:
                merged_group_entities[key].set_members(list(members.values()))
                continue
            if len(controller_ids) < 2:
                continue
            entity = WACInstallationGroupLight(
                key=key,
                name=merged_names[key],
                members=list(members.values()),
            )
            merged_group_entities[key] = entity
            new_entities.append(entity)
        for key, entity in merged_group_entities.items():
            if key not in merged_members:
                entity.set_members([])

        if new_entities:
            async_add_entities(new_entities)

    for controller in installation.controllers:
        coordinator = controller.coordinator
        known_addresses: set[int] = set()
        group_entities: dict[int, WACGroupLight] = {}

        def add_controller_entities(
            controller=controller,
            coordinator=coordinator,
            known_addresses=known_addresses,
            group_entities=group_entities,
        ) -> None:
            new_entities = []
            for address, fixture in (coordinator.data or {}).items():
                if address in known_addresses:
                    continue
                if fixture.get("type") not in SUPPORTED_LIGHT_TYPES:
                    continue
                known_addresses.add(address)
                fixture_identifier = f"{controller.identifier}_fixture_{address}"
                new_entities.append(
                    WACFixtureLight(
                        coordinator, controller, address, fixture, fixture_identifier
                    )
                )

            for address, group in coordinator.groups.items():
                members = [
                    member for member in group.get("fixture", [])
                    if member in (coordinator.data or {})
                    and coordinator.data[member].get("type") in SUPPORTED_LIGHT_TYPES
                ]
                if address in group_entities:
                    group_entities[address].set_members(members)
                elif members:
                    entity = WACGroupLight(coordinator, controller, address, group, members)
                    group_entities[address] = entity
                    new_entities.append(entity)
                else:
                    _LOGGER.debug(
                        "Skipping WAC group %s because it has no supported light fixtures",
                        address,
                    )

            for address in group_entities.keys() - coordinator.groups.keys():
                group_entities[address].set_members([])

            if new_entities:
                async_add_entities(new_entities, config_subentry_id=controller.subentry_id)

        add_controller_entities()
        add_installation_groups()

        def handle_controller_update(add_entities=add_controller_entities) -> None:
            """Update local entities and retry cross-controller group discovery."""
            add_entities()
            add_installation_groups()

        entry.async_on_unload(coordinator.async_add_listener(handle_controller_update))


class WACFixtureLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A WAC light fixture exposed as a Home Assistant light."""
    _attr_has_entity_name = False
    _attr_name = None

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        controller: WACControllerRuntime,
        address: int,
        fixture: dict[str, Any],
        fixture_identifier: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._address = address
        self._fixture_type = int(fixture["type"])
        self._fixture_name = str(fixture.get("name") or f"Fixture {address}")
        self._attr_name = self._fixture_name
        fixture_identifier = fixture_identifier or f"{controller.identifier}_fixture_{address}"
        self._attr_unique_id = f"{controller.identifier}_fixture_{address}"
        if ChildDeviceInfo is not None:
            self._attr_device_info = ChildDeviceInfo(
                identifiers={(DOMAIN, fixture_identifier)},
                name=self._fixture_name,
                parent_device_id=controller.device_id,
            )
        else:
            # Backwards-compatible device hierarchy for Core versions that
            # predate ChildDeviceInfo. The entity platform supplies subentry
            # ownership when it registers this device.
            self._attr_device_info = {
                "identifiers": {(DOMAIN, fixture_identifier)},
                "name": self._fixture_name,
                "via_device": (DOMAIN, controller.identifier),
            }
        self._min_kelvin = DEFAULT_MIN_KELVIN
        self._max_kelvin = DEFAULT_MAX_KELVIN
        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        self._update_capabilities(fixture)

    def _update_capabilities(self, fixture: dict[str, Any]) -> None:
        """Refresh advertised capabilities without replacing the HA entity."""
        self._fixture_type = int(fixture.get("type", self._fixture_type))
        detail = fixture.get("detail") or {}
        reported_min = self._valid_kelvin(detail.get("minColorTemp"))
        reported_max = self._valid_kelvin(detail.get("maxColorTemp"))
        minimum = reported_min or DEFAULT_MIN_KELVIN
        maximum = reported_max or DEFAULT_MAX_KELVIN
        if minimum >= maximum:
            minimum, maximum = DEFAULT_MIN_KELVIN, DEFAULT_MAX_KELVIN
        if self._fixture_type in TUNABLE_WHITE_TYPES:
            modes = {ColorMode.COLOR_TEMP}
        elif self._fixture_type == TYPE_RGBW:
            modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
            minimum = reported_min or DEFAULT_RGBW_MIN_KELVIN
            maximum = reported_max or DEFAULT_MAX_KELVIN
            if minimum >= maximum:
                minimum, maximum = DEFAULT_RGBW_MIN_KELVIN, DEFAULT_MAX_KELVIN
        else:
            modes = {ColorMode.BRIGHTNESS}
        self._min_kelvin = minimum
        self._max_kelvin = maximum
        self._attr_supported_color_modes = modes
        if ColorMode.COLOR_TEMP in modes:
            self._attr_min_color_temp_kelvin = minimum
            self._attr_max_color_temp_kelvin = maximum
        else:
            self._attr_min_color_temp_kelvin = None
            self._attr_max_color_temp_kelvin = None

    def _handle_coordinator_update(self) -> None:
        """Apply newly reported fixture capabilities and update the same entity."""
        fixture = self._fixture
        if fixture:
            self._update_capabilities(fixture)
        super()._handle_coordinator_update()

    @staticmethod
    def _valid_kelvin(value: Any) -> int | None:
        """Return a plausible Kelvin value."""
        try:
            kelvin = int(value)
        except (TypeError, ValueError):
            return None
        return kelvin if 1000 <= kelvin <= 20000 else None

    @property
    def _fixture(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._address, {})

    @property
    def _state(self) -> dict[str, Any]:
        return self._fixture.get("state") or {}

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._address in (self.coordinator.data or {})
            and self._fixture.get("type", self._fixture_type) in SUPPORTED_LIGHT_TYPES
            and self._state.get("online", True) is not False
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose detailed fixture information for troubleshooting."""
        detail = self._fixture.get("detail") or {}
        return {
            "fixture_address": self._address,
            "fixture_type": self._fixture.get("type"),
            "online": self._state.get("online"),
            "mode": self._state.get("mode"),
            "color_mode": self._state.get("colormode"),
            "fixture_model": detail.get("model"),
            "led_driver": detail.get("ledDriver"),
            "firmware_version": detail.get("fwVer"),
            "schematic_version": detail.get("schemVer"),
            "pcb_version": detail.get("pcbVer"),
            "bus_version": detail.get("busVer"),
            "rated_current_ma": detail.get("currentOutput"),
            "configured_current_level": detail.get("currentLevel"),
            "device_capabilities": detail.get("devAbility"),
        }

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
            return round(
                self._min_kelvin
                + (step_index - 1) * (self._max_kelvin - self._min_kelvin) / 6
            )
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
        if (
            ATTR_COLOR_TEMP_KELVIN in kwargs
            and ColorMode.COLOR_TEMP in self._attr_supported_color_modes
        ):
            requested_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            if self._fixture_type in TUNABLE_WHITE_TYPES:
                step = round(
                    1
                    + 6 * (requested_kelvin - self._min_kelvin)
                    / (self._max_kelvin - self._min_kelvin)
                )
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


class WACInstallationGroupLight(LightEntity):
    """A name-matched group merged across every controller in the installation."""

    _attr_has_entity_name = False
    _attr_name = None
    _attr_icon = "mdi:lightbulb-group"

    def __init__(self, key: str, name: str, members: list[dict[str, Any]]) -> None:
        self._key = key
        self._group_name = f"All controllers · {name}"
        self._attr_name = self._group_name
        self._attr_device_info = {
            "identifiers": {(DOMAIN, INSTALLATION_DEVICE_IDENTIFIER)},
            "name": "WAC Lighting Installation",
            "manufacturer": MANUFACTURER,
            "model": "ColorScaping Installation",
        }
        self._members: list[dict[str, Any]] = []
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        self._attr_unique_id = f"installation_group_{digest}"
        self._member_keys: set[tuple[str, int]] = set()
        self._listening_controller_ids: set[str] = set()
        self.set_members(members)

    async def async_added_to_hass(self) -> None:
        """Listen to each member controller's independent coordinator."""
        await super().async_added_to_hass()
        self._attach_member_listeners()

    def set_members(self, members: list[dict[str, Any]]) -> None:
        """Replace membership while preserving this group's HA entity identity."""
        self._members = list(members)
        self._member_keys = {
            (item["controller"].identifier, int(item["address"]))
            for item in self._members
        }
        self._update_capabilities()
        if getattr(self, "hass", None) is not None:
            self._attach_member_listeners()
            self.async_write_ha_state()

    def _attach_member_listeners(self) -> None:
        """Subscribe once to every controller represented in the group."""
        for item in self._members:
            controller = item["controller"]
            if controller.identifier in self._listening_controller_ids:
                continue
            self._listening_controller_ids.add(controller.identifier)
            self.async_on_remove(
                controller.coordinator.async_add_listener(self._handle_member_update)
            )

    def _handle_member_update(self) -> None:
        """Refresh group capabilities and state after any member poll."""
        self._update_capabilities()
        self.async_write_ha_state()

    def _update_capabilities(self) -> None:
        """Recompute the union of member fixture capabilities."""
        fixtures = [
            (item["controller"].coordinator.data or {}).get(item["address"])
            for item in self._members
        ]
        fixtures = [fixture for fixture in fixtures if fixture]
        types = {fixture.get("type") for fixture in fixtures}
        modes = set()
        if types & (TUNABLE_WHITE_TYPES | {TYPE_RGBW}):
            modes.add(ColorMode.COLOR_TEMP)
        if TYPE_RGBW in types:
            modes.add(ColorMode.RGB)
        if not modes:
            modes.add(ColorMode.BRIGHTNESS)
        self._attr_supported_color_modes = modes
        if ColorMode.COLOR_TEMP in modes:
            ranges = [
                WACGroupLight._fixture_kelvin_range(fixture)
                for fixture in fixtures
                if fixture.get("type") in TUNABLE_WHITE_TYPES | {TYPE_RGBW}
            ]
            self._attr_min_color_temp_kelvin = min(item[0] for item in ranges)
            self._attr_max_color_temp_kelvin = max(item[1] for item in ranges)
        else:
            self._attr_min_color_temp_kelvin = None
            self._attr_max_color_temp_kelvin = None

    @property
    def name(self) -> str:
        return self._group_name

    @property
    def _fixtures(self) -> list[tuple[WACControllerRuntime, int, dict[str, Any]]]:
        result = []
        for item in self._members:
            controller = item["controller"]
            fixture = (controller.coordinator.data or {}).get(item["address"])
            if fixture:
                result.append((controller, item["address"], fixture))
        return result

    @property
    def available(self) -> bool:
        return any(
            controller.coordinator.last_update_success
            and (fixture.get("state") or {}).get("online", True) is not False
            for controller, _, fixture in self._fixtures
        )

    @property
    def is_on(self) -> bool:
        return any(
            (fixture.get("state") or {}).get("status") is True
            for _, _, fixture in self._fixtures
        )

    @property
    def brightness(self) -> int | None:
        levels = []
        for _, _, fixture in self._fixtures:
            level = (fixture.get("state") or {}).get("level")
            if level is not None:
                levels.append(max(0, min(10000, int(level))))
        return round(sum(levels) / len(levels) * 255 / 10000) if levels else None

    @property
    def color_mode(self) -> ColorMode | None:
        if not self.is_on:
            return None
        states = [
            fixture.get("state") or {}
            for _, _, fixture in self._fixtures
            if (fixture.get("state") or {}).get("status")
        ]
        modes = {str(state.get("colormode", "")).upper() for state in states}
        if "RGB" in modes and ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        if "CCT" in modes and ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.COLOR_TEMP in self._attr_supported_color_modes:
            return ColorMode.COLOR_TEMP
        if ColorMode.RGB in self._attr_supported_color_modes:
            return ColorMode.RGB
        return ColorMode.BRIGHTNESS

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        colors = []
        for _, _, fixture in self._fixtures:
            state = fixture.get("state") or {}
            if (
                fixture.get("type") == TYPE_RGBW
                and state.get("status")
                and str(state.get("colormode", "")).upper() == "RGB"
            ):
                try:
                    colors.append(
                        tuple(
                            max(0, min(255, int(state[key])))
                            for key in ("red", "green", "blue")
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
        if not colors:
            return None
        return tuple(
            round(sum(color[i] for color in colors) / len(colors))
            for i in range(3)
        )

    @property
    def color_temp_kelvin(self) -> int | None:
        values = []
        for _, _, fixture in self._fixtures:
            state = fixture.get("state") or {}
            if not state.get("status") or str(state.get("colormode", "")).upper() != "CCT":
                continue
            value = WACFixtureLight._valid_kelvin(state.get("mixColorTemp"))
            if value is not None:
                values.append(value)
            elif (
                fixture.get("type") in TUNABLE_WHITE_TYPES
                and state.get("colorTempLevel") is not None
            ):
                minimum, maximum = WACGroupLight._fixture_kelvin_range(fixture)
                try:
                    step = max(1, min(7, int(state["colorTempLevel"])))
                    values.append(round(minimum + (step - 1) * (maximum - minimum) / 6))
                except (TypeError, ValueError):
                    pass
        return round(sum(values) / len(values)) if values else None

    async def _async_apply(self, state_builder) -> None:
        """Apply commands sequentially per controller, in parallel across controllers."""
        grouped: dict[str, tuple[WACControllerRuntime, list[tuple[int, dict[str, Any]]]]] = {}
        for controller, address, fixture in self._fixtures:
            state = state_builder(fixture)
            if not state:
                continue
            if controller.identifier not in grouped:
                grouped[controller.identifier] = (controller, [])
            grouped[controller.identifier][1].append((address, state))

        if not grouped:
            return

        async def apply_controller(
            controller: WACControllerRuntime,
            commands: list[tuple[int, dict[str, Any]]],
        ) -> list[Exception]:
            controller_errors = []
            for address, state in commands:
                try:
                    await controller.coordinator.async_control_fixture(address, state)
                except Exception as err:  # Continue with remaining fixtures on this controller.
                    controller_errors.append(err)
            return controller_errors

        # A controller fronts a shared SCM bus. Serialize its commands to avoid
        # overlapping REST operations, while allowing independent controllers
        # to process their own bus in parallel.
        results = await asyncio.gather(
            *(
                apply_controller(controller, commands)
                for controller, commands in grouped.values()
            ),
            return_exceptions=True,
        )
        errors = [
            error
            for result in results
            for error in (
                result if isinstance(result, list) else [result]
            )
        ]
        command_count = sum(len(commands) for _, commands in grouped.values())
        if errors:
            raise HomeAssistantError(
                f"Failed to control {len(errors)} of {command_count} WAC group members: {errors[0]}"
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        def build_state(fixture: dict[str, Any]) -> dict[str, Any]:
            fixture_type = fixture.get("type")
            state: dict[str, Any] = {"status": True}
            if ATTR_BRIGHTNESS in kwargs:
                state["level"] = round(kwargs[ATTR_BRIGHTNESS] * 10000 / 255)
            if ATTR_RGB_COLOR in kwargs and fixture_type == TYPE_RGBW:
                red, green, blue = kwargs[ATTR_RGB_COLOR]
                state.update({"red": red, "green": green, "blue": blue, "requestedMode": 2})
            if ATTR_COLOR_TEMP_KELVIN in kwargs:
                kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
                if fixture_type in TUNABLE_WHITE_TYPES:
                    minimum, maximum = WACGroupLight._fixture_kelvin_range(fixture)
                    step = round(1 + 6 * (kelvin - minimum) / (maximum - minimum))
                    state["colorTempLevel"] = max(1, min(7, step))
                elif fixture_type == TYPE_RGBW:
                    state.update(
                        {
                            "red": 255,
                            "green": 255,
                            "blue": 255,
                            "mixColorTemp": kelvin,
                            "requestedMode": 1,
                        }
                    )
            return state
        await self._async_apply(build_state)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_apply(lambda fixture: {"status": False})


class WACGroupLight(CoordinatorEntity[WACDataUpdateCoordinator], LightEntity):
    """A WAC lighting group controlled through the transformer's group API."""

    _attr_has_entity_name = False
    _attr_name = None
    _attr_icon = "mdi:lightbulb-group"

    def __init__(
        self,
        coordinator: WACDataUpdateCoordinator,
        controller: WACControllerRuntime,
        address: int,
        group: dict[str, Any],
        members: list[int],
    ) -> None:
        super().__init__(coordinator)
        self._address = address
        group_name = group.get("name") or f"Lighting group {address}"
        self._group_name = f"{controller.title} · {group_name}"
        self._attr_name = self._group_name
        self._members = members
        self._attr_unique_id = f"{controller.identifier}_group_{address}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, controller.identifier)},
        }

        self._update_capabilities()

    def set_members(self, members: list[int]) -> None:
        """Refresh group membership without replacing the Home Assistant entity."""
        self._members = list(members)
        self._update_capabilities()
        if getattr(self, "hass", None) is not None:
            self.async_write_ha_state()

    def _update_capabilities(self) -> None:
        """Recompute the union of member fixture capabilities."""
        member_fixtures = [
            self.coordinator.data[member]
            for member in self._members
            if member in (self.coordinator.data or {})
        ]
        member_types = {fixture.get("type") for fixture in member_fixtures}
        modes = set()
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

    def _handle_coordinator_update(self) -> None:
        """Refresh capabilities after fixture inventory changes."""
        self._update_capabilities()
        super()._handle_coordinator_update()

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
                colors.append(
                    tuple(
                        max(0, min(255, int(state[key])))
                        for key in ("red", "green", "blue")
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        if not colors:
            return None
        return tuple(
            round(sum(color[index] for color in colors) / len(colors))
            for index in range(3)
        )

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
        if (
            ATTR_COLOR_TEMP_KELVIN in kwargs
            and ColorMode.COLOR_TEMP in self._attr_supported_color_modes
        ):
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
