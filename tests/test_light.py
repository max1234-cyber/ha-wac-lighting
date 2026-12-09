"""Tests for WAC fixture and location-wide group light entities."""
from __future__ import annotations  # noqa: I001

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN, ATTR_RGB_COLOR, ColorMode,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import CONF_LOCATION_ID, DOMAIN
from custom_components.wac_lighting.light import (
    DEFAULT_MAX_KELVIN, DEFAULT_RGBW_MIN_KELVIN, SUPPORTED_LIGHT_TYPES,
    WACFixtureLight, WACGroupLight,
)

MAC = "02:00:00:00:00:01"


@pytest.fixture
def entry():
    return MockConfigEntry(
        domain=DOMAIN,
        title="WAC Main Residence",
        data={CONF_LOCATION_ID: "location-1"},
        version=2,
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
def test_supported_fixture_types(entry, coordinator, fixture_type):
    entity = WACFixtureLight(
        coordinator, entry, (MAC, 1), {"addr": 1, "type": fixture_type, "name": "Garden"}
    )
    assert entity.name == "Garden"
    assert entity.unique_id == f"location-1_{MAC}_1"
    assert entity.device_info["identifiers"] == {("wac_lighting", f"controller_{MAC}")}
    if fixture_type == 2:
        assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP, ColorMode.RGB}
    elif fixture_type in (1, 14, 15):
        assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP}
    else:
        assert set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}


def test_fixture_device_info_is_a_child_of_its_location(entry, coordinator):
    entity = WACFixtureLight(
        coordinator, entry, (MAC, 1), {"addr": 1, "type": 0}, "location-device"
    )
    info = entity.device_info
    if isinstance(info, dict):
        # HA versions without ChildDeviceInfo use the legacy via_device link.
        assert info["identifiers"] == {("wac_lighting", f"controller_{MAC}")}
        assert info["via_device"] == ("wac_lighting", "location_location-1")
    else:
        assert info.identifiers == {("wac_lighting", f"controller_{MAC}")}
        assert info.parent_device_id == "location-device"


def test_kelvin_limits_use_reported_values(entry, coordinator):
    entity = WACFixtureLight(
        coordinator, entry, (MAC, 1),
        {"addr": 1, "type": 1, "detail": {"minColorTemp": 2500, "maxColorTemp": 6000}},
    )
    assert entity.min_color_temp_kelvin == 2500
    assert entity.max_color_temp_kelvin == 6000


def test_rgbw_kelvin_limits_use_default_when_missing(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 2})
    assert entity.min_color_temp_kelvin == DEFAULT_RGBW_MIN_KELVIN
    assert entity.max_color_temp_kelvin == DEFAULT_MAX_KELVIN


@pytest.mark.parametrize(
    ("level", "expected"),
    [(0, 0), (5000, 128), (10000, 255), (12000, 255), (-1, 0)],
)
def test_brightness_conversion(entry, coordinator, level, expected):
    coordinator.data = {(MAC, 1): {"state": {"level": level}}}
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 0})
    assert entity.brightness == expected


def test_fixture_state_properties(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {"state": {
            "status": True, "online": True, "colormode": "RGB",
            "red": 10, "green": 20, "blue": 30, "mixColorTemp": 3200,
        }}
    }
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 2})
    assert entity.is_on is True
    assert entity.available is True
    assert entity.color_mode == ColorMode.RGB
    assert entity.rgb_color == (10, 20, 30)
    assert entity.color_temp_kelvin == 3200
    assert entity.extra_state_attributes["controller_mac"] == MAC


def test_offline_and_missing_fixtures_are_unavailable(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 0})
    coordinator.data = {(MAC, 1): {"state": {"online": False}}}
    assert entity.available is False
    coordinator.data = {}
    assert entity.available is False


@pytest.mark.parametrize(
    ("step", "expected"),
    [(1, 2000), (4, 4250), (7, 6500), (0, 2000), (8, 6500)],
)
def test_tunable_white_step_to_kelvin(entry, coordinator, step, expected):
    coordinator.data = {(MAC, 1): {"state": {"colorTempLevel": step}}}
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 1})
    assert entity.color_temp_kelvin == expected


def test_group_light_aggregates_state_and_has_group_icon(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {"type": 0, "state": {"status": True, "level": 5000}},
        (MAC, 2): {"type": 0, "state": {"status": False, "level": 10000}},
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"addr": 9, "name": "Front yard"},
        [(MAC, 1), (MAC, 2)],
    )
    assert entity.name == "Front yard"
    assert entity.icon == "mdi:lightbulb-group"
    assert entity.is_on is True
    assert entity.brightness == 191
    assert set(entity.supported_color_modes) == {ColorMode.BRIGHTNESS}


def test_group_update_rebuilds_members_and_capabilities(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
        (MAC, 2): {"type": 1, "detail": {"minColorTemp": 2200, "maxColorTemp": 5000}, "state": {}},
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"name": "Original"}, [(MAC, 1), (MAC, 2)]
    )
    coordinator.data = {
        (MAC, 3): {"type": 0, "state": {"status": True, "level": 5000}},
    }
    entity.async_write_ha_state = MagicMock()
    entity.update_group({"name": "Rebuilt"}, [(MAC, 3)])

    assert entity.name == "Rebuilt"
    assert entity._members == [(MAC, 3)]
    assert entity.supported_color_modes == {ColorMode.BRIGHTNESS}
    assert entity._attr_min_color_temp_kelvin is None
    assert entity._attr_max_color_temp_kelvin is None
    entity.async_write_ha_state.assert_called_once_with()


def test_group_capabilities_are_union_of_member_types(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {"type": 1, "detail": {"minColorTemp": 2200, "maxColorTemp": 5000}, "state": {}},
        (MAC, 2): {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
        (MAC, 3): {"type": 0, "state": {}},
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"name": "Mixed"},
        [(MAC, 1), (MAC, 2), (MAC, 3)],
    )
    assert set(entity.supported_color_modes) == {ColorMode.COLOR_TEMP, ColorMode.RGB}
    assert entity.min_color_temp_kelvin == 2200
    assert entity.max_color_temp_kelvin == 6500


def test_group_aggregates_rgb_and_cct_state(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {
            "type": 2,
            "state": {
                "status": True, "colormode": "RGB",
                "red": 10, "green": 20, "blue": 30,
            },
        },
        (MAC, 2): {
            "type": 2,
            "state": {
                "status": True, "colormode": "RGB",
                "red": 30, "green": 40, "blue": 50,
            },
        },
        (MAC, 3): {"type": 1, "state": {"status": True, "colormode": "CCT", "colorTempLevel": 4}},
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"name": "Mixed"},
        [(MAC, 1), (MAC, 2), (MAC, 3)],
    )
    assert entity.rgb_color == (20, 30, 40)
    assert entity.color_temp_kelvin == 4250


def test_group_color_uses_partial_automation_state_without_colormode(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {
            "type": 2,
            "state": {
                "status": True, "red": 10, "green": 20, "blue": 30,
            },
        },
        (MAC, 2): {
            "type": 2,
            "state": {
                "status": True, "red": 30, "green": 40, "blue": 50,
                "mixColorTemp": 4000, "requestedMode": 1,
            },
        },
    }
    entity = WACGroupLight(
        coordinator, entry, 9, {"name": "Mixed"}, [(MAC, 1), (MAC, 2)]
    )

    # RGB state without colormode is inferred from the RGB channels.
    # Explicit CCT intent takes precedence over the white RGB channel values.
    assert entity.color_mode == ColorMode.RGB
    assert entity.rgb_color == (10, 20, 30)
    assert entity.color_temp_kelvin == 4000


async def test_group_turn_on_controls_location_group(entry, coordinator):
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Front yard"}, [(MAC, 1)])
    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128})
    coordinator.async_control_group.assert_awaited_once_with(9, {"status": True, "level": 5020})


async def test_group_cct_sends_union_of_supported_control_fields(entry, coordinator):
    coordinator.data = {
        (MAC, 1): {"type": 1, "detail": {"minColorTemp": 2000, "maxColorTemp": 6500}, "state": {}},
        (MAC, 2): {"type": 2, "detail": {"minColorTemp": 2700, "maxColorTemp": 6500}, "state": {}},
    }
    entity = WACGroupLight(coordinator, entry, 9, {"name": "Mixed"}, [(MAC, 1), (MAC, 2)])
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4250})
    coordinator.async_control_group.assert_awaited_once_with(
        9, {
            "status": True, "colorTempLevel": 4, "red": 255, "green": 255,
            "blue": 255, "mixColorTemp": 4250, "requestedMode": 1,
        },
    )


async def test_group_rgb_control(entry, coordinator):
    coordinator.data = {(MAC, 2): {"type": 2, "state": {}}}
    entity = WACGroupLight(coordinator, entry, 9, {"name": "RGB"}, [(MAC, 2)])
    await entity.async_turn_on(**{ATTR_RGB_COLOR: (10, 20, 30)})
    coordinator.async_control_group.assert_awaited_once_with(
        9, {"status": True, "red": 10, "green": 20, "blue": 30, "requestedMode": 2}
    )


async def test_fixture_turn_on_and_off(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 0})
    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128})
    coordinator.async_control_fixture.assert_awaited_once_with(
        MAC, 1, {"status": True, "level": 5020}
    )
    await entity.async_turn_off()
    coordinator.async_control_fixture.assert_awaited_with(MAC, 1, {"status": False})


async def test_tunable_white_control(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 1})
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4250})
    coordinator.async_control_fixture.assert_awaited_once_with(
        MAC, 1, {"status": True, "colorTempLevel": 4}
    )


async def test_rgbw_rgb_and_cct_controls(entry, coordinator):
    entity = WACFixtureLight(coordinator, entry, (MAC, 1), {"addr": 1, "type": 2})
    await entity.async_turn_on(**{ATTR_RGB_COLOR: (10, 20, 30)})
    coordinator.async_control_fixture.assert_awaited_with(
        MAC, 1, {"status": True, "red": 10, "green": 20, "blue": 30, "requestedMode": 2}
    )
    await entity.async_turn_on(**{ATTR_COLOR_TEMP_KELVIN: 4000})
    coordinator.async_control_fixture.assert_awaited_with(
        MAC, 1, {
            "status": True, "red": 255, "green": 255, "blue": 255,
            "mixColorTemp": 4000, "requestedMode": 1,
        }
    )
