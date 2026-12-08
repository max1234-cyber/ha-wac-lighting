"""Tests for controller and fixture diagnostics."""
from __future__ import annotations

from unittest.mock import MagicMock

from homeassistant.helpers.entity import EntityCategory

from custom_components.wac_lighting.const import DOMAIN
from custom_components.wac_lighting.runtime import WACControllerRuntime
from custom_components.wac_lighting.sensor import (
    WACControllerConnectionSensor,
    WACControllerDiagnosticSensor,
    WACFixtureDiagnosticSensor,
)


def _controller(data=None, device_info=None):
    coordinator = MagicMock()
    coordinator.data = data or {}
    coordinator.device_info = device_info or {}
    coordinator.last_update_success = True
    coordinator.async_add_listener.return_value = lambda: None
    return WACControllerRuntime(
        subentry_id="controller-1",
        title="Garden East",
        data={},
        identifier="08:A6:F7:6C:2A:4C",
        coordinator=coordinator,
        device_id="controller-device",
    )


def test_controller_diagnostic_sensor_reads_metadata_and_unit():
    controller = _controller(device_info={"fwVer": "01.04.0196", "uptimeSeconds": 1234})
    firmware = WACControllerDiagnosticSensor(
        controller, "firmware_version", "Firmware version", "fwVer"
    )
    uptime = WACControllerDiagnosticSensor(
        controller, "uptime", "Uptime", "uptimeSeconds"
    )

    assert firmware.native_value == "01.04.0196"
    assert firmware.entity_category == EntityCategory.DIAGNOSTIC
    assert uptime.native_value == 1234
    assert uptime.native_unit_of_measurement == "s"


def test_controller_diagnostic_sensor_omits_non_scalar_values():
    controller = _controller(device_info={"deviceName": {"unexpected": "mapping"}})
    entity = WACControllerDiagnosticSensor(
        controller, "reported_name", "Controller-reported name", "deviceName"
    )
    assert entity.native_value is None


def test_connection_sensor_tracks_only_its_controller():
    controller = _controller()
    entity = WACControllerConnectionSensor(controller)

    assert entity.available is True
    assert entity.native_value == "Connected"
    assert entity.icon == "mdi:lan-connect"

    controller.coordinator.last_update_success = False
    assert entity.available is True
    assert entity.native_value == "Unavailable"
    assert entity.icon == "mdi:lan-disconnect"


def test_fixture_diagnostic_sensor_reports_online_hardware_details():
    fixture = {
        "addr": 7,
        "type": 1,
        "state": {
            "online": True,
            "mode": "CCT",
            "colormode": "CCT",
            "level": 7000,
            "requestedMode": 1,
        },
        "detail": {
            "model": "WAC-Path-1",
            "ledDriver": "Driver-A",
            "fwVer": "1.2.3",
            "schemVer": "4",
            "pcbVer": "5",
            "busVer": "6",
            "currentOutput": 350,
            "currentLevel": 8000,
            "devAbility": 3,
        },
    }
    controller = _controller(data={7: fixture})
    entity = WACFixtureDiagnosticSensor(
        controller, 7, "08:A6:F7:6C:2A:4C_fixture_7", "Path lights"
    )

    assert entity.native_value == "online"
    assert entity.entity_category == EntityCategory.DIAGNOSTIC
    assert entity.extra_state_attributes == {
        "fixture_address": 7,
        "fixture_type": 1,
        "mode": "CCT",
        "color_mode": "CCT",
        "brightness_level": 7000,
        "requested_mode": 1,
        "hardware_model": "WAC-Path-1",
        "led_driver": "Driver-A",
        "fixture_firmware": "1.2.3",
        "schematic_version": "4",
        "pcb_version": "5",
        "bus_version": "6",
        "rated_current_ma": 350,
        "configured_current_level": 8000,
        "device_capabilities": 3,
    }
    assert entity.device_info["identifiers"] == {
        (DOMAIN, "08:A6:F7:6C:2A:4C_fixture_7")
    }


def test_fixture_diagnostic_sensor_handles_offline_and_missing_state():
    controller = _controller(data={7: {"state": {"online": False}}})
    entity = WACFixtureDiagnosticSensor(
        controller, 7, "fixture_7", "Path lights"
    )
    assert entity.native_value == "offline"

    controller.coordinator.data = {7: {"name": "Path lights"}}
    assert entity.native_value == "unknown"
