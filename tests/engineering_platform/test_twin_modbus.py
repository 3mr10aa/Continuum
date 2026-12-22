"""Modbus TCP: register encoding, error handling and a live exchange with a real server."""
from __future__ import annotations

import pytest

from continuum_mcp.engineering_platform.twin.connectors.modbus import (
    ModbusError, ModbusPoint, ModbusTcpClient, ModbusTelemetryConnector, float_to_registers, registers_to_float,
    registers_to_int32)


def test_float_register_roundtrip_both_word_orders():
    for value in (0.0, 1.5, -21.75, 1234.5):
        big = float_to_registers(value, "big")
        little = float_to_registers(value, "little")
        assert registers_to_float(big, "big") == pytest.approx(value)
        assert registers_to_float(little, "little") == pytest.approx(value)
        assert big == list(reversed(little))


def test_int32_conversion_is_signed_aware():
    assert registers_to_int32([0x0001, 0x0002]) == 65538
    assert registers_to_int32([0xFFFF, 0xFFFF]) == -1
    assert registers_to_int32([0xFFFF, 0xFFFF], signed=False) == 4294967295
    assert registers_to_int32([0x0002, 0x0001], word_order="little") == 65538


def test_point_validation():
    with pytest.raises(ValueError, match="register type"):
        ModbusPoint("p", 1, "bar", register="magnet")
    with pytest.raises(ValueError, match="data type"):
        ModbusPoint("p", 1, "bar", data_type="float64")
    assert ModbusPoint("p", 1, "bar", data_type="float32").register_count == 2


def test_unreachable_server_raises():
    client = ModbusTcpClient("127.0.0.1", 1, timeout=1.0)
    with pytest.raises(ModbusError, match="cannot reach Modbus server"):
        client.connect()


def test_live_reads_of_registers_coils_and_inputs(modbus_server):
    client = ModbusTcpClient(modbus_server["host"], modbus_server["port"], timeout=3)
    points = [
        ModbusPoint("tank.level", 1, "mm", "holding", "uint16"),
        ModbusPoint("pump.flow", 2, "m3/h", "holding", "float32"),
        ModbusPoint("pump.running", 1, "bool", "coil", "bool"),
        ModbusPoint("panel.temp", 1, "degC", "input", "uint16", scale=0.1),
    ]
    connector = ModbusTelemetryConnector(client, points)
    info = connector.connect()
    assert info.protocol == "modbus-tcp"
    assert info.handshake["probe_point"] == "tank.level"
    readings = {reading.point_id: reading for reading in connector.read()}
    assert readings["tank.level"].value == pytest.approx(1234)
    assert readings["pump.flow"].value == pytest.approx(21.5, rel=1e-6)
    assert readings["pump.running"].value == pytest.approx(1.0)
    assert readings["panel.temp"].value == pytest.approx(77.7, rel=1e-6)
    connector.disconnect()


def test_live_writes_are_verified_by_read_back(modbus_server):
    client = ModbusTcpClient(modbus_server["host"], modbus_server["port"], timeout=3)
    points = [
        ModbusPoint("tank.level", 1, "mm", "holding", "uint16"),
        ModbusPoint("pump.flow", 2, "m3/h", "holding", "float32"),
        ModbusPoint("pump.running", 1, "bool", "coil", "bool"),
    ]
    connector = ModbusTelemetryConnector(client, points)
    connector.connect()
    try:
        register = connector.write("tank.level", 2500)
        assert register.verified and register.confirmed == pytest.approx(2500)
        flow = connector.write("pump.flow", 33.75)
        assert flow.verified and flow.confirmed == pytest.approx(33.75, rel=1e-6)
        coil = connector.write("pump.running", 0)
        assert coil.verified and coil.confirmed == pytest.approx(0.0)
        after = {reading.point_id: reading.value for reading in connector.read()}
        assert after["tank.level"] == pytest.approx(2500)
        assert after["pump.running"] == pytest.approx(0.0)
    finally:
        connector.disconnect()


def test_write_to_input_register_point_is_refused(modbus_server):
    client = ModbusTcpClient(modbus_server["host"], modbus_server["port"], timeout=3)
    connector = ModbusTelemetryConnector(client, [ModbusPoint("panel.temp", 1, "degC", "input", "uint16")])
    connector.connect()
    try:
        with pytest.raises(ModbusError, match="read-only"):
            connector.write("panel.temp", 25.0)
    finally:
        connector.disconnect()


def test_out_of_range_address_returns_a_modbus_exception(modbus_server):
    client = ModbusTcpClient(modbus_server["host"], modbus_server["port"], timeout=3)
    client.connect()
    try:
        with pytest.raises(ModbusError, match="Modbus exception"):
            client.read_holding_registers(60000, 4)
    finally:
        client.close()
