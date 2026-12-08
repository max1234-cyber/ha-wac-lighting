"""Tests for WAC fixture light capabilities and command translation."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_RGB_COLOR,
    ColorMode,
)

from custom_components.wac_lighting.light import (
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    DEFAULT_RGBW_MIN_KELVIN,
    SUPPORTED_LIGHT_TYPES,
    WACFixtureLight,
    WACGroupLight,
)
from custom_components.wac_lighting.runtime import WACControllerRuntime


@pytest.fixture
def entry(coordinator):
    return WACControllerRuntime(
        subentry_id="controller-subentry",
        title="Garden East",
        data={},
        identifier="08:A6:F7:6C:2A:4C",
        coordinator=coordinator,
        device_id="controller-device",
    )


@pytest.fixture
def coordinator():
    value = MagicMock()
    value.data = {}
    value.last_update_success = True
    value.async_add_listener.return_value = lambda: None
    value.async_control_fixture = AsyncMock()
    value.async_control_group = AsyncMock()
    return value


@pytest.mark.parametrize("fixture_type", sorted(SUPPORTED_LIGHT_TYPES))
def test_supported_fixture_types_have_expected_color_modes(entry, coordinator, fixture_type):
    entity = WACFixtureLight(
        coordinator, entry, 1, {"addr": 1, "type": fixture_type, "name": "Garden"}
    )
    assert entity.name == "Garden"
    assert entity.unique_id == "08:A6:F7:6C:2A:4C_fixture_1"
    if fixture_type == 2:
        assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP, ColorMode.RGB}
    elif fixture_type in (1, 14, 15):
        assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP}
    else:
        assert set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}


def test_kelvin_limits_use_reported_values(entry, coordinator):
    entity = WACFixtureLight(
        coordinator,
        entry,
        1,
        {"addr": 1, "type": 1, "detail": {"minColorTemp": 2500, "maxColorTemp": 6000}},
    )
    assert entity.min_color_temp_kelvin == 2500
    assert entity.max_color_temp_kelvin == 6000


def test_rgbw_kelvin_limits_use_default_when_missing(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 2})
    assert entity.min_color_temp_kelvin == DEFAULT_RGBW_MIN_KELVIN
    assert entity.max_color_temp_kelvin == DEFAULT_MAX_KELVIN


def test_invalid_kelvin_limits_fall_back(entry, coordinator):
    entity = WACFixtureLight(
        coordinator,
        entry,
        1,
        {"addr": 1, "type": 1, "detail": {"minColorTemp": 9000, "maxColorTemp": 2000}},
    )
    assert entity.min_color_temp_kelvin == DEFAULT_MIN_KELVIN
    assert entity.max_color_temp_kelvin == DEFAULT_MAX_KELVIN


@pytest.mark.parametrize(
    ("level", "expected"),
    [(0, 0), (5000, 128), (10000, 255), (12000, 255), (-1, 0)],
)
def test_brightness_conversion(entry, coordinator, level, expected):
    coordinator.data = {1: {"state": {"level": level}}}
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 0})
    assert entity.brightness == expected


def test_state_properties(entry, coordinator):
    coordinator.data = {
        1: {
            "state": {
                "status": True,
                "online": True,
                "colormode": "RGB",
                "red": 10,
                "green": 20,
                "blue": 30,
                "mixColorTemp": 3200,
            }
        }
    }
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 2})
    assert entity.is_on is True
    assert entity.available is True
    assert entity.color_mode == ColorMode.RGB
    assert entity.rgb_color == (10, 20, 30)
    assert entity.color_temp_kelvin == 3200


def test_offline_and_missing_fixtures_are_unavailable(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 0})
    coordinator.data = {1: {"state": {"online": False}}}
    assert entity.available is False
    coordinator.data = {}
    assert entity.available is False


@pytest.mark.parametrize(
    ("step", "expected"),
    [(1, 2000), (4, 4250), (7, 6500), (0, 2000), (8, 6500)],
)
def test_tunable_white_step_to_kelvin(entry, coordinator, step, expected):
    coordinator.data = {1: {"state": {"colorTempLevel": step}}}
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 1})
    assert entity.color_temp_kelvin == expected


def test_group_light_aggregates_state_and_has_group_icon(entry, coordinator):
    from custom_components.wac_lighting.light import WACGroupLight

    coordinator.data = {
        1: {"state": {"status": True, "level": 5000}},
        2: {"state": {"status": False, "level": 10000}},
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"addr": 9, "name": "Front yard", "fixture": [1, 2]}, [1, 2]
    )
    assert entity.name == "Garden East · Front yard"
    assert entity.icon == "mdi:lightbulb-group"
    assert entity.is_on is True
    assert entity.brightness == 191
    assert set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}


def test_group_light_computes_union_of_member_capabilities(entry, coordinator):
    coordinator.data = {
        1: {"type": 1, "detail": {"minColorTemp": 2200, "maxColorTemp": 5000}, "state": {}},
        2: {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
        3: {"type": 0, "state": {}},
    }
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Mixed"}, [1, 2, 3])
    assert set(entity.supported_color_modes) == {
        ColorMode.COLOR_TEMP, ColorMode.RGB
    }
    assert entity.min_color_temp_kelvin == 2200
    assert entity.max_color_temp_kelvin == 6500


def test_group_light_aggregates_rgb_and_cct_state(entry, coordinator):
    coordinator.data = {
        1: {
            "type": 2,
            "state": {"status": True, "colormode": "RGB", "red": 10, "green": 20, "blue": 30},
        },
        2: {
            "type": 2,
            "state": {"status": True, "colormode": "RGB", "red": 30, "green": 40, "blue": 50},
        },
        3: {"type": 1, "state": {"status": True, "colormode": "CCT", "colorTempLevel": 4}},
    }
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Mixed"}, [1, 2, 3])
    assert entity.rgb_color == (20, 30, 40)
    assert entity.color_temp_kelvin == 4250


async def test_group_light_turn_on_controls_group(entry, coordinator):

    entity = WACGroupLight(coordinator, entry, 9, {"addr": 9, "name": "Front yard"}, [1])
    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128})
    coordinator.async_control_group.assert_awaited_once_with(9, {"status": True, "level": 5020})


async def test_group_light_sends_union_of_cct_control_fields(entry, coordinator):
    coordinator.data = {
        1: {"type": 1, "detail": {"minColorTemp": 2000, "maxColorTemp": 6500}, "state": {}},
        2: {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
    }
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Mixed"}, [1, 2])
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4250})
    coordinator.async_control_group.assert_awaited_once_with(
        9,
        {
            "status": True,
            "colorTempLevel": 4,
            "red": 255,
            "green": 255,
            "blue": 255,
            "mixColorTemp": 4250,
            "requestedMode": 1,
        },
    )


async def test_group_light_sends_rgb_control_fields(entry, coordinator):
    coordinator.data = {2: {"type": 2, "state": {}}}
    entity = WACGroupLight(coordinator, entry, 9, {"name": "RGB"}, [2])
    await entity.async_turn_on(**{ATTR_RGB_COLOR: (10, 20, 30)})
    coordinator.async_control_group.assert_awaited_once_with(
        9, {"status": True, "red": 10, "green": 20, "blue": 30, "requestedMode": 2}
    )


async def test_turn_on_translates_brightness(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 0})
    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128})
    coordinator.async_control_fixture.assert_awaited_once_with(1, {"status": True, "level": 5020})


async def test_turn_on_translates_tunable_white(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 1})
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4250})
    coordinator.async_control_fixture.assert_awaited_once_with(
        1, {"status": True, "colorTempLevel": 4}
    )


async def test_turn_on_translates_rgbw_rgb(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 2})
    await entity.async_turn_on(**{ATTR_RGB_COLOR: (10, 20, 30)})
    coordinator.async_control_fixture.assert_awaited_once_with(
        1, {"status": True, "red": 10, "green": 20, "blue": 30, "requestedMode": 2}
    )


async def test_turn_on_translates_rgbw_color_temperature(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 2})
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4000})
    coordinator.async_control_fixture.assert_awaited_once_with(
        1,
        {
            "status": True,
            "red": 255,
            "green": 255,
            "blue": 255,
            "mixColorTemp": 4000,
            "requestedMode": 1,
        },
    )


async def test_turn_off(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, 1, {"addr": 1, "type": 0})
    await entity.async_turn_off()
    coordinator.async_control_fixture.assert_awaited_once_with(1, {"status": False})


async def test_installation_group_serializes_commands_per_controller(entry, coordinator):
    from custom_components.wac_lighting.light import WACInstallationGroupLight

    second_coordinator = MagicMock()
    second_coordinator.data = {
        3: {"addr": 3, "type": 0, "state": {"status": True}}
    }
    second_coordinator.async_control_fixture = AsyncMock()
    second_controller = WACControllerRuntime(
        subentry_id="controller-west",
        title="Garden West",
        data={},
        identifier="08:A6:F7:6C:2A:4D",
        coordinator=second_coordinator,
        device_id="controller-west-device",
    )
    coordinator.data = {
        1: {"addr": 1, "type": 0, "state": {"status": True}},
        2: {"addr": 2, "type": 0, "state": {"status": True}},
    }
    entity = WACInstallationGroupLight(
        "front yard",
        "Front yard",
        [
            {"controller": entry, "address": 1},
            {"controller": entry, "address": 2},
            {"controller": second_controller, "address": 3},
        ],
    )

    await entity.async_turn_off()

    from unittest.mock import call

    coordinator.async_control_fixture.assert_has_awaits(
        [call(1, {"status": False}), call(2, {"status": False})]
    )
    second_coordinator.async_control_fixture.assert_awaited_once_with(
        3, {"status": False}
    )


def _installation_controller(identifier, fixture_data):
    coordinator = MagicMock()
    coordinator.data = fixture_data
    coordinator.last_update_success = True
    coordinator.async_add_listener.return_value = lambda: None
    coordinator.async_control_fixture = AsyncMock()
    return WACControllerRuntime(
        subentry_id=identifier,
        title=identifier,
        data={},
        identifier=identifier,
        coordinator=coordinator,
        device_id=f"{identifier}-device",
    )


def test_installation_group_aggregates_state_across_controllers():
    from custom_components.wac_lighting.light import WACInstallationGroupLight

    east = _installation_controller(
        "east",
        {
            1: {"addr": 1, "type": 2, "state": {
                "status": True, "online": True, "level": 5000,
                "colormode": "RGB", "red": 10, "green": 20, "blue": 30,
            }},
        },
    )
    west = _installation_controller(
        "west",
        {
            2: {"addr": 2, "type": 1, "state": {
                "status": True, "online": True, "level": 9000,
                "colormode": "CCT", "colorTempLevel": 4,
            }},
        },
    )
    entity = WACInstallationGroupLight(
        "front yard",
        "Front yard",
        [{"controller": east, "address": 1}, {"controller": west, "address": 2}],
    )

    assert entity.available is True
    assert entity.is_on is True
    assert entity.brightness == 178
    assert entity.color_mode == ColorMode.RGB
    assert entity.rgb_color == (10, 20, 30)
    assert entity.color_temp_kelvin == 4250
    assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP, ColorMode.RGB}


def test_installation_group_is_available_when_any_member_controller_is_healthy():
    from custom_components.wac_lighting.light import WACInstallationGroupLight

    east = _installation_controller(
        "east", {1: {"addr": 1, "type": 0, "state": {"online": True, "status": False}}}
    )
    west = _installation_controller(
        "west", {2: {"addr": 2, "type": 0, "state": {"online": False, "status": False}}}
    )
    west.coordinator.last_update_success = False
    entity = WACInstallationGroupLight(
        "yard", "Yard", [{"controller": east, "address": 1}, {"controller": west, "address": 2}]
    )
    assert entity.available is True
    assert entity.is_on is False
    assert entity.color_mode is None


async def test_installation_group_turn_on_routes_commands_to_each_controller():
    from custom_components.wac_lighting.light import WACInstallationGroupLight

    east = _installation_controller(
        "east", {1: {"addr": 1, "type": 0, "state": {"status": False}}}
    )
    west = _installation_controller(
        "west", {2: {"addr": 2, "type": 2, "state": {"status": False}}}
    )
    entity = WACInstallationGroupLight(
        "yard", "Yard", [{"controller": east, "address": 1}, {"controller": west, "address": 2}]
    )

    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128, ATTR_RGB_COLOR: (10, 20, 30)})

    east.coordinator.async_control_fixture.assert_awaited_once_with(
        1, {"status": True, "level": 5020}
    )
    west.coordinator.async_control_fixture.assert_awaited_once_with(
        2, {"status": True, "level": 5020, "red": 10, "green": 20, "blue": 30, "requestedMode": 2}
    )


async def test_installation_group_turns_off_all_members_and_continues_after_failure():
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.wac_lighting.light import WACInstallationGroupLight

    east = _installation_controller(
        "east", {1: {"addr": 1, "type": 0, "state": {"status": True}}}
    )
    west = _installation_controller(
        "west", {2: {"addr": 0, "type": 0, "state": {"status": True}}}
    )
    east.coordinator.async_control_fixture.side_effect = HomeAssistantError("offline")
    entity = WACInstallationGroupLight(
        "yard", "Yard", [{"controller": east, "address": 1}, {"controller": west, "address": 2}]
    )

    with pytest.raises(HomeAssistantError, match="Failed to control 1 of 2"):
        await entity.async_turn_off()

    east.coordinator.async_control_fixture.assert_awaited_once_with(1, {"status": False})
    west.coordinator.async_control_fixture.assert_awaited_once_with(2, {"status": False})



def test_fixture_capabilities_update_without_recreating_entity(entry, coordinator):
    entity = WACFixtureLight(
        coordinator, entry, 1, {"addr": 1, "type": 0, "name": "Path lights"}
    )
    original_unique_id = entity.unique_id

    entity._update_capabilities(
        {
            "addr": 1,
            "type": 1,
            "detail": {"minColorTemp": 2400, "maxColorTemp": 6100},
        }
    )

    assert entity.unique_id == original_unique_id
    assert entity.name == "Path lights"
    assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP}
    assert entity.min_color_temp_kelvin == 2400
    assert entity.max_color_temp_kelvin == 6100


def test_installation_group_adds_members_and_recomputes_capabilities():
    from custom_components.wac_lighting.light import WACInstallationGroupLight

    east = _installation_controller(
        "east", {1: {"addr": 1, "type": 0, "state": {"status": True}}}
    )
    west = _installation_controller(
        "west",
        {
            2: {
                "addr": 2,
                "type": 2,
                "detail": {"minColorTemp": 2800, "maxColorTemp": 6200},
                "state": {"status": True},
            }
        },
    )
    entity = WACInstallationGroupLight(
        "yard", "Yard", [{"controller": east, "address": 1}]
    )
    original_unique_id = entity.unique_id

    entity.set_members([
        {"controller": east, "address": 1},
        {"controller": west, "address": 2},
    ])
    entity.set_members([
        {"controller": east, "address": 1},
        {"controller": west, "address": 2},
    ])

    assert entity.unique_id == original_unique_id
    assert len(entity._members) == 2
    assert len(entity._fixtures) == 2
    assert set(entity.supported_color_modes) == {
        ColorMode.COLOR_TEMP, ColorMode.RGB
    }
    assert entity.min_color_temp_kelvin == 2800
    assert entity.max_color_temp_kelvin == 6200



def test_native_group_membership_and_capabilities_refresh_in_place(entry, coordinator):
    coordinator.data = {
        1: {"addr": 1, "type": 0, "state": {}},
        2: {
            "addr": 2,
            "type": 2,
            "detail": {"minColorTemp": 2800, "maxColorTemp": 6200},
            "state": {},
        },
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"name": "Front yard"}, [1]
    )
    original_unique_id = entity.unique_id

    entity.set_members([1, 2])

    assert entity.unique_id == original_unique_id
    assert entity._members == [1, 2]
    assert set(entity.supported_color_modes) == {
        ColorMode.COLOR_TEMP, ColorMode.RGB
    }
    assert entity.min_color_temp_kelvin == 2800
    assert entity.max_color_temp_kelvin == 6200

    entity.set_members([1])
    assert set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}
