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
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import CONF_MAC, DOMAIN
from custom_components.wac_lighting.light import (
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    DEFAULT_RGBW_MIN_KELVIN,
    SUPPORTED_LIGHT_TYPES,
    WACFixtureLight,
    WACGroupLight,
)


@pytest.fixture
def entry():
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC Transformer",
        data={CONF_MAC: "08:A6:F7:6C:2A:4C"},
    )


@pytest.fixture
def coordinator():
    value = MagicMock()
    value.data = {}
    value.last_update_success = True
    value.async_add_listener.return_value = lambda: None
    value.async_control_fixture = AsyncMock()
    return value


@pytest.mark.parametrize("fixture_type", sorted(SUPPORTED_LIGHT_TYPES))
def test_supported_fixture_types_have_expected_color_modes(entry, coordinator, fixture_type):
    entity = WACFixtureLight(
        coordinator, entry, 1, {"addr": 1, "type": fixture_type, "name": "Garden"}
    )
    assert entity.name == "Garden"
    assert entity.unique_id == "08:A6:F7:6C:2A:4C_1"
    assert ColorMode.BRIGHTNESS in entity.supported_color_modes
    if fixture_type == 2:
        assert entity.supported_color_modes == [ColorMode.BRIGHTNESS, ColorMode.COLOR_TEMP, ColorMode.RGB] or set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS, ColorMode.COLOR_TEMP, ColorMode.RGB}
    elif fixture_type in (1, 14, 15):
        assert ColorMode.COLOR_TEMP in entity.supported_color_modes
    else:
        assert entity.supported_color_modes == [ColorMode.BRIGHTNESS] or set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}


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


@pytest.mark.parametrize(("level", "expected"), [(0, 0), (5000, 128), (10000, 255), (12000, 255), (-1, 0)])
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


@pytest.mark.parametrize(("step", "expected"), [(1, 2000), (4, 4250), (7, 6500), (0, 2000), (8, 6500)])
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
    assert entity.name == "Front yard"
    assert entity.icon == "mdi:lightbulb-group"
    assert entity.is_on is True
    assert entity.brightness == 191
    assert entity.supported_color_modes == [ColorMode.BRIGHTNESS]


def test_group_light_computes_union_of_member_capabilities(entry, coordinator):
    coordinator.data = {
        1: {"type": 1, "detail": {"minColorTemp": 2200, "maxColorTemp": 5000}, "state": {}},
        2: {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
        3: {"type": 0, "state": {}},
    }
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Mixed"}, [1, 2, 3])
    assert set(entity.supported_color_modes) == {
        ColorMode.BRIGHTNESS, ColorMode.COLOR_TEMP, ColorMode.RGB
    }
    assert entity.min_color_temp_kelvin == 2200
    assert entity.max_color_temp_kelvin == 6500


def test_group_light_aggregates_rgb_and_cct_state(entry, coordinator):
    coordinator.data = {
        1: {"type": 2, "state": {"status": True, "colormode": "RGB", "red": 10, "green": 20, "blue": 30}},
        2: {"type": 2, "state": {"status": True, "colormode": "RGB", "red": 30, "green": 40, "blue": 50}},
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
