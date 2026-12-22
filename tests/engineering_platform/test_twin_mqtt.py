"""MQTT: packet encoding, wildcard matching and a live exchange with a real broker."""
from __future__ import annotations

import json
import threading
import time

import pytest

from continuum_mcp.engineering_platform.twin.connectors.mqtt import (
    MqttClient, MqttError, MqttPoint, MqttTelemetryConnector, _encode_remaining_length, topic_matches)


@pytest.mark.parametrize("value,expected", [
    (0, b"\x00"),
    (127, b"\x7f"),
    (128, b"\x80\x01"),
    (16383, b"\xff\x7f"),
    (16384, b"\x80\x80\x01"),
])
def test_remaining_length_encoding(value, expected):
    assert _encode_remaining_length(value) == expected


@pytest.mark.parametrize("filters,topic,expected", [
    ("plant/+/pressure", "plant/pump1/pressure", True),
    ("plant/+/pressure", "plant/pump1/temperature", False),
    ("plant/#", "plant/pump1/pressure", True),
    ("plant/#", "plant", True),  # per MQTT 3.1.1, "#" also matches the parent level
    ("plant/pump1/pressure", "plant/pump1/pressure", True),
    ("plant/pump1/pressure", "plant/pump1/pressure/extra", False),
])
def test_topic_matching(filters, topic, expected):
    assert topic_matches(filters, topic) is expected


def test_unreachable_broker_raises_a_clear_error():
    client = MqttClient("127.0.0.1", 1, timeout=1.0)
    with pytest.raises(MqttError, match="cannot reach MQTT broker"):
        client.connect()


def test_connector_requires_a_unit_for_every_point():
    with pytest.raises(ValueError):
        MqttPoint("p", "topic", "")


def test_live_publish_subscribe_and_write(mqtt_broker):
    host, port = mqtt_broker["host"], mqtt_broker["port"]
    points = [MqttPoint("pump1.pressure", "plant/pump1/pressure", "bar")]
    connector = MqttTelemetryConnector(MqttClient(host, port, client_id="continuum-sub", timeout=5), points)
    info = connector.connect()
    assert info.handshake["granted_qos"]["plant/pump1/pressure"] == 1
    assert info.data_origin == "live"

    publisher = MqttClient(host, port, client_id="continuum-pub", timeout=5)
    publisher.connect()
    publisher.publish("plant/pump1/pressure",
                      json.dumps({"value": 4.25, "unit": "bar", "timestamp": "2026-12-22T18:00:00+00:00"}),
                      qos=1)
    readings = connector.read()
    assert len(readings) == 1
    reading = readings[0]
    assert reading.point_id == "pump1.pressure"
    assert reading.value == pytest.approx(4.25)
    assert reading.unit == "bar"
    assert reading.timestamp.isoformat() == "2026-12-22T18:00:00+00:00"

    # A second subscriber proves the set-point really reached the broker.
    command_listener = MqttClient(host, port, client_id="continuum-cmd", timeout=5)
    command_listener.connect()
    command_listener.subscribe("plant/pump1/pressure/set", qos=1)
    result = connector.write("pump1.pressure", 4.5)
    assert result.verified and result.confirmation == "broker-ack"
    received = command_listener.poll(timeout=3.0)
    assert received, "the command topic received nothing"
    payload = json.loads(received[0].text())
    assert payload["value"] == pytest.approx(4.5)
    publisher.disconnect()
    command_listener.disconnect()
    connector.disconnect()


def test_live_write_confirmed_by_device_echo(mqtt_broker):
    host, port = mqtt_broker["host"], mqtt_broker["port"]
    points = [MqttPoint("pump1.pressure", "plant/pump1/pressure", "bar")]
    connector = MqttTelemetryConnector(
        MqttClient(host, port, client_id="continuum-echo", timeout=5), points,
        echo_topic_template="{topic}", echo_timeout=4.0)
    connector.connect()

    device = MqttClient(host, port, client_id="continuum-device", timeout=5)
    device.connect()
    device.subscribe("plant/pump1/pressure/set", qos=1)
    stop = threading.Event()

    def device_loop():
        while not stop.is_set():
            for message in device.poll(timeout=0.2):
                command = json.loads(message.text())
                device.publish("plant/pump1/pressure",
                               json.dumps({"value": command["value"], "unit": "bar"}), qos=1)

    thread = threading.Thread(target=device_loop, daemon=True)
    thread.start()
    try:
        result = connector.write("pump1.pressure", 6.75)
    finally:
        stop.set()
        thread.join(timeout=3)
        device.disconnect()
        connector.disconnect()
    assert result.confirmation == "device-echo", result.as_dict()
    assert result.verified
    assert result.confirmed == pytest.approx(6.75)
