"""Modbus TCP client and telemetry connector, standard library only.

Implements the Modbus application protocol over TCP (MBAP header) for the
function codes a building plant actually exposes: read coils, discrete inputs,
holding registers and input registers, and write single/multiple coils and
registers. Writes are verified by reading the value back, which is the only
confirmation a Modbus client can honestly give.
"""
from __future__ import annotations

import socket
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from .base import (ConnectionInfo, ConnectorError, Reading, TelemetryConnector, WriteResult)

__all__ = ["ModbusError", "ModbusTcpClient", "ModbusPoint", "ModbusTelemetryConnector", "ModbusWriteResult",
           "MODBUS_EXCEPTIONS"]

MODBUS_EXCEPTIONS = {
    1: "illegal function",
    2: "illegal data address",
    3: "illegal data value",
    4: "server device failure",
    5: "acknowledge",
    6: "server device busy",
    8: "memory parity error",
    10: "gateway path unavailable",
    11: "gateway target device failed to respond",
}


class ModbusError(ConnectorError):
    """The Modbus server rejected the request or the exchange failed."""


@dataclass(frozen=True)
class ModbusWriteResult:
    address: int
    requested: int
    confirmed: int | None
    verified: bool

    def as_dict(self) -> dict[str, Any]:
        return {"address": self.address, "requested": self.requested, "confirmed": self.confirmed,
                "verified": self.verified}


class ModbusTcpClient:
    """Blocking Modbus TCP master with transaction handling."""

    def __init__(self, host: str, port: int = 502, *, unit_id: int = 1, timeout: float = 3.0):
        self.host = host
        self.port = int(port)
        self.unit_id = int(unit_id)
        self.timeout = float(timeout)
        self._socket: socket.socket | None = None
        self._transaction = 0
        self.last_error: str | None = None

    @property
    def connected(self) -> bool:
        return self._socket is not None

    def connect(self) -> None:
        if self._socket is not None:
            raise ModbusError("client is already connected")
        try:
            self._socket = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self._socket.settimeout(self.timeout)
        except OSError as exc:
            self.last_error = str(exc)
            raise ModbusError(f"cannot reach Modbus server {self.host}:{self.port}: {exc}") from None

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None

    def _request(self, pdu: bytes) -> bytes:
        if self._socket is None:
            raise ModbusError("Modbus client is not connected")
        self._transaction = (self._transaction + 1) % 65536
        transaction_id = self._transaction
        frame = struct.pack("!HHHB", transaction_id, 0, len(pdu) + 1, self.unit_id) + pdu
        try:
            self._socket.sendall(frame)
            header = self._recv_exact(7)
        except OSError as exc:
            self.last_error = str(exc)
            self.close()
            raise ModbusError(f"Modbus exchange failed: {exc}") from None
        received_transaction, protocol_id, length, unit_id = struct.unpack("!HHHB", header)
        if protocol_id != 0:
            raise ModbusError(f"unexpected protocol id {protocol_id}")
        if received_transaction != transaction_id:
            raise ModbusError(f"transaction id mismatch: sent {transaction_id}, received {received_transaction}")
        if unit_id != self.unit_id:
            raise ModbusError(f"unit id mismatch: expected {self.unit_id}, received {unit_id}")
        body = self._recv_exact(max(0, length - 1))
        if not body:
            raise ModbusError("empty Modbus response")
        function = body[0]
        if function & 0x80:
            code = body[1] if len(body) > 1 else 0
            raise ModbusError(f"Modbus exception {code}: {MODBUS_EXCEPTIONS.get(code, 'unknown')}")
        if function != pdu[0]:
            raise ModbusError(f"response function {function} does not match request {pdu[0]}")
        return body

    def _recv_exact(self, count: int) -> bytes:
        assert self._socket is not None
        data = bytearray()
        while len(data) < count:
            chunk = self._socket.recv(count - len(data))
            if not chunk:
                raise ModbusError("server closed the connection")
            data.extend(chunk)
        return bytes(data)

    # -- reads -----------------------------------------------------------
    def _read_bits(self, function: int, address: int, count: int) -> list[bool]:
        if count < 1 or count > 2000:
            raise ValueError("coil/input count must be 1..2000")
        body = self._request(struct.pack("!BHH", function, address, count))
        byte_count = body[1]
        raw = body[2:2 + byte_count]
        bits = []
        for index in range(count):
            byte = raw[index // 8]
            bits.append(bool(byte & (1 << (index % 8))))
        return bits

    def _read_registers(self, function: int, address: int, count: int) -> list[int]:
        if count < 1 or count > 125:
            raise ValueError("register count must be 1..125")
        body = self._request(struct.pack("!BHH", function, address, count))
        byte_count = body[1]
        if byte_count != count * 2:
            raise ModbusError(f"register byte count {byte_count} does not match {count} registers")
        return list(struct.unpack(f"!{count}H", body[2:2 + byte_count]))

    def read_coils(self, address: int, count: int) -> list[bool]:
        return self._read_bits(1, address, count)

    def read_discrete_inputs(self, address: int, count: int) -> list[bool]:
        return self._read_bits(2, address, count)

    def read_holding_registers(self, address: int, count: int) -> list[int]:
        return self._read_registers(3, address, count)

    def read_input_registers(self, address: int, count: int) -> list[int]:
        return self._read_registers(4, address, count)

    # -- writes ----------------------------------------------------------
    def write_coil(self, address: int, value: bool) -> int:
        payload = 0xFF00 if value else 0x0000
        body = self._request(struct.pack("!BHH", 5, address, payload))
        return struct.unpack("!H", body[2:4])[0]

    def write_register(self, address: int, value: int) -> int:
        if not 0 <= int(value) <= 0xFFFF:
            raise ValueError("register value must fit in 16 bits")
        body = self._request(struct.pack("!BHH", 6, address, int(value)))
        return struct.unpack("!H", body[2:4])[0]

    def write_registers(self, address: int, values: Sequence[int]) -> int:
        if not 1 <= len(values) <= 123:
            raise ValueError("write between 1 and 123 registers")
        payload = struct.pack(f"!{len(values)}H", *[int(v) & 0xFFFF for v in values])
        body = self._request(struct.pack("!BHHB", 16, address, len(values), len(payload)) + payload)
        return struct.unpack("!H", body[2:4])[0]

    def write_coils(self, address: int, values: Sequence[bool]) -> int:
        if not 1 <= len(values) <= 1968:
            raise ValueError("write between 1 and 1968 coils")
        packed = bytearray((len(values) + 7) // 8)
        for index, value in enumerate(values):
            if value:
                packed[index // 8] |= 1 << (index % 8)
        body = self._request(struct.pack("!BHHB", 15, address, len(values), len(packed)) + bytes(packed))
        return struct.unpack("!H", body[2:4])[0]

    # -- typed helpers ---------------------------------------------------
    def read_float32(self, address: int, *, word_order: str = "big") -> float:
        registers = self.read_holding_registers(address, 2)
        return registers_to_float(registers, word_order)

    def write_float32(self, address: int, value: float, *, word_order: str = "big") -> None:
        self.write_registers(address, float_to_registers(value, word_order))


def registers_to_float(registers: Sequence[int], word_order: str = "big") -> float:
    if word_order not in ("big", "little"):
        raise ValueError("word order must be 'big' or 'little'")
    first, second = registers[0], registers[1]
    if word_order == "little":
        first, second = second, first
    return struct.unpack("!f", struct.pack("!HH", first, second))[0]


def float_to_registers(value: float, word_order: str = "big") -> list[int]:
    if word_order not in ("big", "little"):
        raise ValueError("word order must be 'big' or 'little'")
    high, low = struct.unpack("!HH", struct.pack("!f", float(value)))
    return [low, high] if word_order == "little" else [high, low]


def registers_to_int32(registers: Sequence[int], *, signed: bool = True, word_order: str = "big") -> int:
    first, second = registers[0], registers[1]
    if word_order == "little":
        first, second = second, first
    raw = (first << 16) | second
    if signed and raw & 0x80000000:
        raw -= 1 << 32
    return raw


@dataclass(frozen=True)
class ModbusPoint:
    point_id: str
    address: int
    unit: str
    register: str = "holding"          # holding | input | coil | discrete
    data_type: str = "uint16"          # uint16 | int16 | uint32 | int32 | float32 | bool
    scale: float = 1.0
    offset: float = 0.0
    word_order: str = "big"

    def __post_init__(self):
        if self.register not in ("holding", "input", "coil", "discrete"):
            raise ValueError(f"unsupported register type: {self.register}")
        if self.data_type not in ("uint16", "int16", "uint32", "int32", "float32", "bool"):
            raise ValueError(f"unsupported data type: {self.data_type}")
        if self.address < 0:
            raise ValueError("register address cannot be negative")

    @property
    def register_count(self) -> int:
        return 2 if self.data_type in ("uint32", "int32", "float32") else 1


class ModbusTelemetryConnector(TelemetryConnector):
    protocol = "modbus-tcp"
    is_simulator = False

    def __init__(self, client: ModbusTcpClient, points: Sequence[ModbusPoint]):
        self.client = client
        self.points = {point.point_id: point for point in points}
        if len(self.points) != len(points):
            raise ValueError("Modbus point ids must be unique")
        self._info: ConnectionInfo | None = None

    @property
    def connected(self) -> bool:
        return self.client.connected

    def connect(self) -> ConnectionInfo:
        self.client.connect()
        # A real read proves the unit answers, not just that the socket opened.
        first = next(iter(self.points.values()))
        probe = self._read_point(first)
        self._info = ConnectionInfo(
            protocol="modbus-tcp", endpoint=f"{self.client.host}:{self.client.port}",
            security="none (plain TCP)", server_identity=f"unit {self.client.unit_id}",
            handshake={"probe_point": first.point_id, "probe_value": probe.value})
        return self._info

    def disconnect(self) -> None:
        self.client.close()

    def _read_point(self, point: ModbusPoint) -> Reading:
        client = self.client
        if point.register == "coil":
            raw = client.read_coils(point.address, 1)[0]
            value = 1.0 if raw else 0.0
        elif point.register == "discrete":
            raw = client.read_discrete_inputs(point.address, 1)[0]
            value = 1.0 if raw else 0.0
        elif point.register == "input":
            registers = client.read_input_registers(point.address, point.register_count)
            value = self._convert(registers, point)
        else:
            registers = client.read_holding_registers(point.address, point.register_count)
            value = self._convert(registers, point)
        scaled = value * point.scale + point.offset
        return Reading(point.point_id, scaled, point.unit, datetime.now(timezone.utc), "good", raw=value)

    @staticmethod
    def _convert(registers: Sequence[int], point: ModbusPoint) -> float:
        if point.data_type == "uint16":
            return float(registers[0])
        if point.data_type == "int16":
            value = registers[0]
            return float(value - 65536 if value & 0x8000 else value)
        if point.data_type == "uint32":
            return float(registers_to_int32(registers, signed=False, word_order=point.word_order))
        if point.data_type == "int32":
            return float(registers_to_int32(registers, signed=True, word_order=point.word_order))
        if point.data_type == "float32":
            return registers_to_float(registers, point.word_order)
        raise ModbusError(f"point {point.point_id} is a coil and has no register conversion")

    def read(self, points: Sequence[str] | None = None) -> list[Reading]:
        wanted = set(points) if points else None
        readings = []
        for point_id in sorted(self.points):
            if wanted is not None and point_id not in wanted:
                continue
            readings.append(self._read_point(self.points[point_id]))
        return readings

    def write(self, point_id: str, value: float) -> WriteResult:
        point = self.points.get(point_id)
        if point is None:
            raise KeyError(f"unknown Modbus point: {point_id}")
        if point.scale == 0:
            raise ModbusError(f"point {point_id} has a zero scale; the register value cannot be derived")
        raw = (float(value) - point.offset) / point.scale
        now = datetime.now(timezone.utc)
        if point.register in ("input", "discrete"):
            raise ModbusError(f"point {point_id} is read-only ({point.register})")
        if point.register == "coil":
            self.client.write_coil(point.address, bool(round(raw)))
        elif point.data_type == "float32":
            self.client.write_registers(point.address, float_to_registers(raw, point.word_order))
        elif point.data_type in ("uint32", "int32"):
            integer = int(round(raw))
            high = (integer >> 16) & 0xFFFF
            low = integer & 0xFFFF
            self.client.write_registers(point.address, [low, high] if point.word_order == "little" else [high, low])
        else:
            integer = int(round(raw))
            if point.data_type == "int16" and integer < 0:
                integer += 65536
            self.client.write_register(point.address, integer)
        confirmed = self._read_point(point).value
        verified = abs(confirmed - float(value)) <= max(1e-6, abs(float(value)) * 1e-6)
        return WriteResult(point_id, float(value), confirmed, verified, "read-back" if verified else "read-back-mismatch",
                           now, {"address": point.address, "register": point.register})
