"""Tests for WAC controller diagnostic sensors."""
from __future__ import annotations  # noqa: I001

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_MAC,
    CONF_DEVICE_NAME,
    CONF_PORT,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACDataUpdateCoordinator
from custom_components.wac_lighting.sensor import (
    WACControllerMetadataSensor,
    WACControllerStatusSensor,
    WACLocationConnectivitySensor,
    WACLocationControllerErrorsSensor,
    WACLocationLastGroupCommandSensor,
    WACLocationLastGroupCommandTimeSensor,
)


def _controller():
    return {
        CONF_MAC: "00:11:22:33:44:55",
        CONF_DEVICE_NAME: "Garden controller",
        CONF_HOST: "192.0.2.10",
        CONF_PORT: 80,
    }


def _coordinator(hass):
    controller = _controller()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_LOCATION_ID: "loc-1",
            CONF_CONTROLLERS: [controller],
        },
        version=1,
    )
    return WACDataUpdateCoordinator(hass, entry), entry, controller


async def test_signal_strength_sensor_reads_device_query_field(hass):
    coordinator, entry, controller = _coordinator(hass)
    mac = controller[CONF_MAC]
    coordinator.controller_info[mac] = {"signalStrength": -63}

    sensor = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "signal_strength"
    )

    assert sensor.native_value == -63
    assert sensor.extra_state_attributes["api_field"] == "signalStrength"


async def test_firmware_and_protocol_sensors_are_unavailable_without_api_metadata(hass):
    coordinator, entry, controller = _coordinator(hass)

    firmware = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "firmware_version"
    )
    protocol = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "protocol_version"
    )

    assert firmware.native_value is None
    assert protocol.native_value is None


async def test_metadata_sensor_accepts_alternate_api_key_spelling(hass):
    coordinator, entry, controller = _coordinator(hass)
    coordinator.controller_info[controller[CONF_MAC]] = {
        "RSSI": -70,
        "hardware_ver": "rev-B",
    }

    signal = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "signal_strength"
    )
    hardware = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "hardware_version"
    )

    assert signal.native_value == -70
    assert signal.extra_state_attributes["api_field"] == "RSSI"
    assert hardware.native_value == "rev-B"


async def test_connection_sensor_exposes_only_stable_connection_details(hass):
    coordinator, entry, controller = _coordinator(hass)
    mac = controller[CONF_MAC]
    coordinator.controller_info[mac] = {
        "deviceName": "Garden controller",
        "signalStrength": -63,
        "firmwareVersion": "01.04.0196",
        "extraDiagnosticField": "reported-by-controller",
    }
    coordinator.controller_status[mac] = "online"
    coordinator.controller_errors[mac] = None

    sensor = WACControllerStatusSensor(
        coordinator, entry, controller, "location-device"
    )

    assert sensor.native_value == "online"
    assert sensor.extra_state_attributes == {
        "mac_address": mac,
        "ip_address": "192.0.2.10",
        "last_error": None,
    }


async def test_communication_counter_sensors_read_device_query_fields(hass):
    coordinator, entry, controller = _coordinator(hass)
    coordinator.controller_info[controller[CONF_MAC]] = {
        "TotalSendTimesm": 55,
        "SendFailTimes": 0,
        "TotalReceiveTimes": 93,
    }

    sends = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "total_sends"
    )
    failures = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "send_failures"
    )
    receives = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "total_receives"
    )

    assert sends.native_value == 55
    assert sends.extra_state_attributes["api_field"] == "TotalSendTimesm"
    assert failures.native_value == 0
    assert failures.extra_state_attributes["api_field"] == "SendFailTimes"
    assert receives.native_value == 93
    assert receives.extra_state_attributes["api_field"] == "TotalReceiveTimes"



async def test_diagnostics_map_fields_from_actual_nested_device_response(hass):
    coordinator, entry, controller = _coordinator(hass)
    mac = controller[CONF_MAC]
    coordinator.controller_info[mac] = {
        "deviceName": "East Controller",
        "systemType": "colorscaping",
        "builtFor": "strutHw",
        "iotmVer": "01.04.0196",
        "restVer": "2.00",
        "scmVer": "07.73",
        "systemSpecificParams": {
            "accessoryType": 255,
            "panelVer": "05.23",
            "plcInfo": {
                "plcVer": "02.04",
                "plcDateInfo": "2023-12-28",
                "plcRPP": "00.02.",
                "plcExtVer": "N01.04.78-L01.01",
                "plcChipType": "unknown(2)",
            },
        },
        "nwkState": {
            "provisioned": True,
            "commissioned": True,
            "rssi": -63,
            "ssid": "example-network",
            "ipAddr": "192.0.2.10",
        },
    }

    sensors = {
        field: WACControllerMetadataSensor(
            coordinator, entry, controller, "location-device", field
        )
        for field in (
            "signal_strength", "firmware_version", "protocol_version",
            "hardware_version", "model",
        )
    }

    assert sensors["signal_strength"].native_value == -63
    assert sensors["signal_strength"].extra_state_attributes["api_field"] == "nwkState.rssi"
    assert sensors["firmware_version"].native_value == "01.04.0196"
    assert sensors["firmware_version"].extra_state_attributes["api_field"] == "iotmVer"
    assert sensors["protocol_version"].native_value == "2.00"
    assert sensors["protocol_version"].extra_state_attributes["api_field"] == "restVer"
    assert sensors["hardware_version"].native_value == "05.23"
    assert (
        sensors["hardware_version"].extra_state_attributes["api_field"]
        == "systemSpecificParams.panelVer"
    )
    assert sensors["model"].native_value == "colorscaping"
    assert sensors["model"].extra_state_attributes["api_field"] == "systemType"

async def test_api_counter_sensors_expose_runtime_request_counts(hass):
    coordinator, entry, controller = _coordinator(hass)
    api = coordinator.apis[controller[CONF_MAC]]
    api.request_count = 42
    api.request_successes = 39
    api.request_errors = 3
    api.last_error = "SCM communication error"

    sensors = {
        field: WACControllerMetadataSensor(
            coordinator, entry, controller, "location-device", field
        )
        for field in ("api_requests", "api_successes", "api_errors")
    }

    assert sensors["api_requests"].native_value == 42
    assert sensors["api_successes"].native_value == 39
    assert sensors["api_errors"].native_value == 3

    status = WACControllerStatusSensor(
        coordinator, entry, controller, "location-device"
    )
    assert "api_requests" not in status.extra_state_attributes
    assert "api_successes" not in status.extra_state_attributes
    assert "api_errors" not in status.extra_state_attributes
    assert "last_api_error" not in status.extra_state_attributes
    assert "device_info" not in status.extra_state_attributes



async def test_location_diagnostic_sensors_summarize_controller_health(hass):
    coordinator, entry, controller = _coordinator(hass)
    mac = controller[CONF_MAC]
    coordinator.controller_status[mac] = "partial"
    coordinator.controller_errors[mac] = "Fixture 12: timeout"

    connectivity = WACLocationConnectivitySensor(coordinator, entry)
    errors = WACLocationControllerErrorsSensor(coordinator, entry)

    assert connectivity.native_value == "0 online, 1 partial / 1"
    assert connectivity.extra_state_attributes == {"Garden controller": "partial"}
    assert errors.native_value == 1
    assert errors.extra_state_attributes == {"Garden controller": "Fixture 12: timeout"}


async def test_location_group_command_diagnostics(hass):
    coordinator, entry, _controller_info = _coordinator(hass)
    from datetime import datetime, timezone

    timestamp = datetime.now(timezone.utc)
    coordinator.last_group_command_status = "partial"
    coordinator.last_group_command_at = timestamp
    coordinator.last_group_command_details = {
        "group_address": 4,
        "controllers_succeeded": ["00:11:22:33:44:55"],
        "controllers_failed": {},
    }

    result = WACLocationLastGroupCommandSensor(coordinator, entry)
    last_command = WACLocationLastGroupCommandTimeSensor(coordinator, entry)

    assert result.native_value == "partial"
    assert result.extra_state_attributes["group_address"] == 4
    assert last_command.native_value == timestamp
