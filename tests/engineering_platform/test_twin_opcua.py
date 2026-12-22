"""OPC UA: NodeId and Variant encoding, plus a live session against a real server."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from continuum_mcp.engineering_platform.twin.connectors.opcua import (
    NodeId, OpcUaClient, OpcUaError, OpcUaPoint, OpcUaTelemetryConnector, _Reader, _Writer, _encode_variant,
    _service_type)


@pytest.mark.parametrize("text,namespace,identifier,kind", [
    ("ns=2;i=5", 2, 5, "numeric"),
    ("i=85", 0, 85, "numeric"),
    ("ns=3;s=DischargePressure", 3, "DischargePressure", "string"),
])
def test_nodeid_parsing(text, namespace, identifier, kind):
    node = NodeId.parse(text)
    assert (node.namespace, node.identifier, node.kind) == (namespace, identifier, kind)


def test_nodeid_rejects_garbage():
    with pytest.raises(OpcUaError):
        NodeId.parse("pump1")


@pytest.mark.parametrize("node,expected_hex", [
    (NodeId(0, 85), "0055"),
    (NodeId(2, 5), "01020500"),
    (NodeId(2, 70000), "02020070110100"),
])
def test_nodeid_encoding(node, expected_hex):
    assert _Writer().nodeid(node).bytes().hex() == expected_hex


def test_nodeid_roundtrip_through_reader():
    for node in (NodeId(0, 12), NodeId(2, 5), NodeId(2, 70000), NodeId(3, "Pressure", "string")):
        encoded = _Writer().nodeid(node).bytes()
        decoded = _Reader(encoded).nodeid()
        assert decoded == node


def test_service_type_is_a_nodeid_not_a_raw_uint32():
    assert _service_type(446).hex() == "0100be01"


def test_variant_encoding_for_writes():
    assert _encode_variant(1.5).hex() == "0b" + "000000000000f83f"
    assert _encode_variant(42).hex() == "06" + "2a000000"
    assert _encode_variant(True).hex() == "0101"
    assert _encode_variant("ok").hex() == "0c020000006f6b"


def test_variant_decode_double_and_string():
    reader = _Reader(bytes.fromhex("0b000000000000f83f"))
    variant = reader.variant()
    assert variant.type_id == 11 and variant.value == pytest.approx(1.5)
    reader = _Reader(bytes.fromhex("0c020000006f6b"))
    assert reader.variant().value == "ok"


def test_datavalue_decoding_with_source_timestamp():
    # mask 0x05 = value + source timestamp
    payload = bytes.fromhex("05") + bytes.fromhex("0b0000000000001440") + (133_000_000_000_000_000).to_bytes(8, "little")
    value = _Reader(payload).datavalue()
    assert value["value"] == pytest.approx(5.0)
    assert isinstance(value["source_timestamp"], datetime)


def test_point_validation():
    with pytest.raises(ValueError, match="scale"):
        OpcUaPoint("p", "ns=2;i=1", "bar", scale=0)
    with pytest.raises(OpcUaError):
        OpcUaPoint("p", "not-a-node", "bar")


def test_unreachable_server_raises():
    client = OpcUaClient("127.0.0.1", 1, timeout=1.0)
    with pytest.raises(OpcUaError, match="cannot reach OPC UA server"):
        client.connect()


def test_live_session_read_and_write(opcua_server):
    client = OpcUaClient(opcua_server["host"], opcua_server["port"], endpoint_path=opcua_server["path"], timeout=5)
    info = client.connect()
    assert info.protocol == "opc-ua"
    assert "None" in info.security
    assert info.handshake["session_id"].startswith("ns=")
    node = opcua_server["nodes"]["pressure"]
    value, timestamp = client.read_value(node)
    assert float(value) == pytest.approx(4.25)
    assert timestamp.tzinfo is not None
    result = client.write(node, 4.75)
    assert result["status"] == 0
    after, _ = client.read_value(node)
    assert float(after) == pytest.approx(4.75)
    client.disconnect()
    assert not client.connected


def test_live_connector_reads_scaled_points_and_verifies_writes(opcua_server):
    points = [
        OpcUaPoint("pump.pressure", opcua_server["nodes"]["pressure"], "bar", writable=True),
        OpcUaPoint("pump.temperature", opcua_server["nodes"]["temperature"], "degC"),
    ]
    connector = OpcUaTelemetryConnector(
        OpcUaClient(opcua_server["host"], opcua_server["port"], endpoint_path=opcua_server["path"], timeout=5),
        points)
    info = connector.connect()
    assert info.handshake["probe_point"] == "pump.pressure"
    readings = {reading.point_id: reading for reading in connector.read()}
    assert set(readings) == {"pump.pressure", "pump.temperature"}
    assert readings["pump.temperature"].unit == "degC"
    assert readings["pump.temperature"].value == pytest.approx(61.5)
    write = connector.write("pump.pressure", 5.5)
    assert write.verified and write.confirmation == "read-back"
    assert write.confirmed == pytest.approx(5.5)
    with pytest.raises(OpcUaError, match="read-only"):
        connector.write("pump.temperature", 70.0)
    connector.disconnect()


def test_read_of_unknown_node_reports_the_status(opcua_server):
    client = OpcUaClient(opcua_server["host"], opcua_server["port"], endpoint_path=opcua_server["path"], timeout=5)
    client.connect()
    try:
        with pytest.raises(OpcUaError, match="Bad"):
            client.read_value("ns=7;s=DoesNotExist")
    finally:
        client.disconnect()
