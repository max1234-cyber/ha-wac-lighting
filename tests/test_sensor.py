"""Tests for WAC controller diagnostic sensors."""
from __future__ import annotations  # noqa: I001

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wac_lighting.const import (
    CONF_CONTROLLERS,
    CONF_FIRMWARE_VERSION,
    CONF_HOST,
    CONF_LOCATION_ID,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    CONF_PROTOCOL_VERSION,
    DOMAIN,
)
from custom_components.wac_lighting.coordinator import WACDataUpdateCoordinator
from custom_components.wac_lighting.sensor import (
    WACControllerMetadataSensor,
    WACControllerStatusSensor,
)


def _controller():
    return {
        CONF_MAC: "00:11:22:33:44:55",
        CONF_NAME: "Garden controller",
        CONF_HOST: "192.0.2.10",
        CONF_PORT: 80,
        CONF_FIRMWARE_VERSION: "01.04.0196",
        CONF_PROTOCOL_VERSION: "1.2",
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


async def test_firmware_and_protocol_sensors_use_config_fallback(hass):
    coordinator, entry, controller = _coordinator(hass)

    firmware = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "firmware_version"
    )
    protocol = WACControllerMetadataSensor(
        coordinator, entry, controller, "location-device", "protocol_version"
    )

    assert firmware.native_value == "01.04.0196"
    assert protocol.native_value == "1.2"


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


async def test_connection_sensor_exposes_full_device_query(hass):
    coordinator, entry, controller = _coordinator(hass)
    coordinator.controller_info[controller[CONF_MAC]] = {
        "deviceName": "Garden controller",
        "signalStrength": -63,
        "firmwareVersion": "01.04.0196",
        "extraDiagnosticField": "reported-by-controller",
    }

    sensor = WACControllerStatusSensor(
        coordinator, entry, controller, "location-device"
    )

    assert sensor.native_value == "online"
    assert sensor.extra_state_attributes["device_info"]["signalStrength"] == -63
    assert (
        sensor.extra_state_attributes["device_info"]["extraDiagnosticField"]
        == "reported-by-controller"
    )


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
    assert status.extra_state_attributes["last_api_error"] == "SCM communication error"
