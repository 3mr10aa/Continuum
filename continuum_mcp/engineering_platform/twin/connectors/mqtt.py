"""MQTT 3.1.1 client and telemetry connector, implemented on the standard library.

The client speaks the wire protocol itself over a socket: CONNECT/CONNACK,
SUBSCRIBE/SUBACK, PUBLISH with QoS 0 and 1, PUBACK, PINGREQ/PINGRESP and
DISCONNECT. No vendor library is required, so the same code runs inside the
Continuum engine on any Windows machine with Python.

Verification: a QoS 1 publish is confirmed by the broker's PUBACK. That proves
the broker accepted the message, not that a device acted on it. A connector can
additionally be given an echo topic, and only then is a write reported as
confirmed by the device.
"""
from __future__ import annotations

import json
import socket
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from .base import (ConnectionInfo, ConnectorError, ConnectorNotConnected, Reading, TelemetryConnector,
                   WriteResult)

__all__ = ["MqttError", "MqttClient", "MqttMessage", "MqttTelemetryConnector", "topic_matches", "MQTT_QOS"]

MQTT_QOS = (0, 1)

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 10, 11, 12, 13, 14

CONNACK_CODES = {
    0: "connection accepted",
    1: "unacceptable protocol version",
    2: "client identifier rejected",
    3: "server unavailable",
    4: "bad user name or password",
    5: "not authorized",
}


class MqttError(ConnectorError):
    """The broker rejected the connection or the protocol exchange failed."""


@dataclass(frozen=True)
class MqttMessage:
    topic: str
    payload: bytes
    qos: int
    retain: bool
    received_at: datetime

    def text(self) -> str:
        return self.payload.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


def _encode_remaining_length(value: int) -> bytes:
    if value < 0 or value > 268_435_455:
        raise ValueError("MQTT remaining length out of range")
    encoded = bytearray()
    while True:
        byte = value % 128
        value //= 128
        if value:
            encoded.append(byte | 0x80)
        else:
            encoded.append(byte)
            return bytes(encoded)


def _encode_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError("MQTT string exceeds 65535 bytes")
    return struct.pack("!H", len(raw)) + raw


def _encode_binary(data: bytes) -> bytes:
    return struct.pack("!H", len(data)) + data


def topic_matches(topic_filter: str, topic: str) -> bool:
    """MQTT wildcard matching: ``+`` for one level, ``#`` for the rest."""
    filter_parts = topic_filter.split("/")
    topic_parts = topic.split("/")
    for index, part in enumerate(filter_parts):
        if part == "#":
            return True
        if index >= len(topic_parts):
            return False
        if part == "+":
            continue
        if part != topic_parts[index]:
            return False
    return len(filter_parts) == len(topic_parts)


class MqttClient:
    """A blocking MQTT 3.1.1 client with explicit packet handling."""

    def __init__(self, host: str, port: int = 1883, *, client_id: str | None = None,
                 username: str | None = None, password: str | None = None, keepalive: int = 60,
                 clean_session: bool = True, timeout: float = 5.0):
        self.host = host
        self.port = int(port)
        self.client_id = client_id or f"continuum-{int(time.time() * 1000) % 100000}"
        self.username = username
        self.password = password
        self.keepalive = int(keepalive)
        self.clean_session = clean_session
        self.timeout = float(timeout)
        self._socket: socket.socket | None = None
        self._packet_id = 0
        self._last_send = 0.0
        self._pending_puback: set[int] = set()
        self.session_present = False
        self.server_keepalive = 0
        self.last_error: str | None = None

    # -- lifecycle -------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._socket is not None

    def _next_packet_id(self) -> int:
        self._packet_id = self._packet_id % 65535 + 1
        return self._packet_id

    def connect(self) -> dict[str, Any]:
        if self._socket is not None:
            raise MqttError("client is already connected")
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as exc:
            self.last_error = str(exc)
            raise MqttError(f"cannot reach MQTT broker {self.host}:{self.port}: {exc}") from None
        sock.settimeout(self.timeout)
        self._socket = sock
        try:
            flags = 0
            if self.clean_session:
                flags |= 0x02
            payload = _encode_string(self.client_id)
            if self.username is not None:
                flags |= 0x80
                payload += _encode_string(self.username)
                if self.password is not None:
                    flags |= 0x40
                    payload += _encode_string(self.password)
            variable = _encode_string("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive)
            body = variable + payload
            self._send(CONNECT << 4, body)
            packet_type, packet_flags, body = self._read_packet()
            if packet_type != CONNACK:
                raise MqttError(f"expected CONNACK, received packet type {packet_type}")
            if len(body) != 2:
                raise MqttError("malformed CONNACK")
            self.session_present = bool(body[0] & 0x01)
            return_code = body[1]
            if return_code != 0:
                raise MqttError(f"broker refused the connection: {CONNACK_CODES.get(return_code, return_code)}")
            return {"session_present": self.session_present, "return_code": return_code}
        except Exception:
            self._close_socket()
            raise

    def disconnect(self) -> None:
        if self._socket is None:
            return
        try:
            self._send(DISCONNECT << 4, b"")
        except OSError:
            pass
        self._close_socket()

    def _close_socket(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None

    # -- packet I/O ------------------------------------------------------
    def _send(self, header_byte: int, body: bytes) -> None:
        if self._socket is None:
            raise ConnectorNotConnected("MQTT client is not connected")
        packet = bytes([header_byte]) + _encode_remaining_length(len(body)) + body
        try:
            self._socket.sendall(packet)
        except OSError as exc:
            self.last_error = str(exc)
            raise MqttError(f"send failed: {exc}") from None
        self._last_send = time.monotonic()

    def _recv_exact(self, count: int) -> bytes:
        assert self._socket is not None
        chunks = bytearray()
        while len(chunks) < count:
            chunk = self._socket.recv(count - len(chunks))
            if not chunk:
                raise MqttError("broker closed the connection")
            chunks.extend(chunk)
        return bytes(chunks)

    def _read_packet(self) -> tuple[int, int, bytes]:
        header = self._recv_exact(1)[0]
        multiplier = 1
        remaining = 0
        while True:
            byte = self._recv_exact(1)[0]
            remaining += (byte & 0x7F) * multiplier
            if not byte & 0x80:
                break
            multiplier *= 128
            if multiplier > 128 ** 3:
                raise MqttError("malformed remaining length")
        body = self._recv_exact(remaining) if remaining else b""
        return header >> 4, header & 0x0F, body

    # -- operations ------------------------------------------------------
    def subscribe(self, topic_filter: str, qos: int = 0) -> int:
        if qos not in MQTT_QOS:
            raise ValueError("only QoS 0 and 1 are supported")
        packet_id = self._next_packet_id()
        body = struct.pack("!H", packet_id) + _encode_string(topic_filter) + bytes([qos])
        self._send((SUBSCRIBE << 4) | 0x02, body)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if not self._wait_readable(deadline - time.monotonic()):
                break
            packet_type, _flags, payload = self._read_packet()
            if packet_type == SUBACK:
                if len(payload) < 3:
                    raise MqttError("malformed SUBACK")
                received_id = struct.unpack("!H", payload[:2])[0]
                if received_id != packet_id:
                    continue
                granted = payload[2]
                if granted == 0x80:
                    raise MqttError(f"broker refused subscription to {topic_filter}")
                return granted
            self._handle_unsolicited(packet_type, payload)
        raise MqttError(f"no SUBACK for {topic_filter} within {self.timeout}s")

    def publish(self, topic: str, payload: bytes | str, qos: int = 0, retain: bool = False) -> int | None:
        if qos not in MQTT_QOS:
            raise ValueError("only QoS 0 and 1 are supported")
        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        header = (PUBLISH << 4) | (qos << 1) | (0x01 if retain else 0x00)
        body = _encode_string(topic)
        packet_id = None
        if qos > 0:
            packet_id = self._next_packet_id()
            body += struct.pack("!H", packet_id)
        body += data
        self._send(header, body)
        if qos == 1 and packet_id is not None:
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                if not self._wait_readable(deadline - time.monotonic()):
                    break
                packet_type, _flags, payload = self._read_packet()
                if packet_type == PUBACK and len(payload) >= 2 and struct.unpack("!H", payload[:2])[0] == packet_id:
                    return packet_id
                self._handle_unsolicited(packet_type, payload)
            raise MqttError(f"no PUBACK for packet {packet_id} within {self.timeout}s")
        return packet_id

    def poll(self, timeout: float = 1.0, max_packets: int = 100) -> list[MqttMessage]:
        messages: list[MqttMessage] = []
        deadline = time.monotonic() + timeout
        while len(messages) < max_packets:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if not self._wait_readable(remaining):
                break
            packet_type, flags, body = self._read_packet()
            message = self._handle_unsolicited(packet_type, body, flags)
            if message is not None:
                messages.append(message)
        self._maybe_ping()
        return messages

    def _wait_readable(self, timeout: float) -> bool:
        assert self._socket is not None
        import select
        try:
            ready, _, _ = select.select([self._socket], [], [], max(0.0, timeout))
        except (OSError, ValueError):
            return False
        return bool(ready)

    def _handle_unsolicited(self, packet_type: int, body: bytes, flags: int = 0) -> MqttMessage | None:
        if packet_type == PUBLISH:
            qos = (flags >> 1) & 0x03
            retain = bool(flags & 0x01)
            topic_length = struct.unpack("!H", body[:2])[0]
            topic = body[2:2 + topic_length].decode("utf-8")
            offset = 2 + topic_length
            if qos > 0:
                packet_id = struct.unpack("!H", body[offset:offset + 2])[0]
                offset += 2
                if qos == 1:
                    self._send(PUBACK << 4, struct.pack("!H", packet_id))
            return MqttMessage(topic, body[offset:], qos, retain, datetime.now(timezone.utc))
        if packet_type == PUBREL:
            if len(body) >= 2:
                self._send(PUBCOMP << 4, body[:2])
            return None
        if packet_type == PUBREC:
            if len(body) >= 2:
                self._send((PUBREL << 4) | 0x02, body[:2])
            return None
        if packet_type == PINGRESP:
            return None
        if packet_type == DISCONNECT:
            self._close_socket()
            return None
        return None

    def _maybe_ping(self) -> None:
        if self._socket is None or self.keepalive <= 0:
            return
        if time.monotonic() - self._last_send >= self.keepalive / 2.0:
            self._send(PINGREQ << 4, b"")


@dataclass(frozen=True)
class MqttPoint:
    point_id: str
    topic: str
    unit: str
    value_key: str = "value"
    quality_key: str = "quality"

    def __post_init__(self):
        if not self.point_id.strip() or not self.topic.strip() or not self.unit.strip():
            raise ValueError("an MQTT point needs an id, a topic and a unit")
        if self.topic.startswith("$"):
            raise ValueError("MQTT topics starting with $ are broker-reserved")


class MqttTelemetryConnector(TelemetryConnector):
    """Subscribe to telemetry topics and publish set-points to command topics."""

    protocol = "mqtt"
    is_simulator = False

    def __init__(self, client: MqttClient, points: Sequence[MqttPoint], *,
                 command_topic_template: str = "{topic}/set",
                 echo_topic_template: str | None = None,
                 echo_timeout: float = 2.0):
        self.client = client
        self.points = {point.point_id: point for point in points}
        if len(self.points) != len(points):
            raise ValueError("MQTT point ids must be unique")
        self.command_topic_template = command_topic_template
        self.echo_topic_template = echo_topic_template
        self.echo_timeout = echo_timeout
        self._info: ConnectionInfo | None = None

    @property
    def connected(self) -> bool:
        return self.client.connected

    def connect(self) -> ConnectionInfo:
        handshake = self.client.connect()
        topics = sorted({point.topic for point in self.points.values()})
        granted = {topic: self.client.subscribe(topic, qos=1) for topic in topics}
        if self.echo_topic_template:
            for topic in sorted({self.echo_topic_template.format(topic=point.topic) for point in self.points.values()}):
                self.client.subscribe(topic, qos=1)
        self._info = ConnectionInfo(
            protocol="mqtt", endpoint=f"{self.client.host}:{self.client.port}",
            security="username/password" if self.client.username else "anonymous",
            server_identity=f"broker at {self.client.host}:{self.client.port}",
            handshake={"session_present": handshake["session_present"], "granted_qos": granted,
                       "protocol_level": 4})
        return self._info

    def disconnect(self) -> None:
        self.client.disconnect()

    def read(self, points: Sequence[str] | None = None) -> list[Reading]:
        wanted = set(points) if points else None
        by_topic = {point.topic: point for point in self.points.values()
                    if wanted is None or point.point_id in wanted}
        readings: list[Reading] = []
        for message in self.client.poll(timeout=self.client.timeout):
            point = by_topic.get(message.topic)
            if point is None:
                continue
            readings.append(self._to_reading(point, message))
        return readings

    @staticmethod
    def _to_reading(point: MqttPoint, message: MqttMessage) -> Reading:
        text = message.text().strip()
        value: float
        quality = "good"
        timestamp = message.received_at
        unit = point.unit
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            if point.value_key not in payload:
                raise MqttError(f"payload on {point.topic} has no {point.value_key!r} field")
            value = float(payload[point.value_key])
            quality = str(payload.get(point.quality_key, "good"))
            unit = str(payload.get("unit", unit))
            if "timestamp" in payload:
                timestamp = datetime.fromisoformat(str(payload["timestamp"]).replace("Z", "+00:00"))
        else:
            try:
                value = float(text)
            except ValueError:
                raise MqttError(f"payload on {point.topic} is not a number: {text[:40]!r}") from None
        return Reading(point.point_id, value, unit, timestamp, quality, raw=text)

    def write(self, point_id: str, value: float) -> WriteResult:
        point = self.points.get(point_id)
        if point is None:
            raise KeyError(f"unknown MQTT point: {point_id}")
        topic = self.command_topic_template.format(topic=point.topic)
        payload = json.dumps({"value": float(value), "unit": point.unit,
                              "timestamp": datetime.now(timezone.utc).isoformat()})
        self.client.publish(topic, payload, qos=1)
        now = datetime.now(timezone.utc)
        if not self.echo_topic_template:
            return WriteResult(point_id, float(value), None, True, "broker-ack", now,
                               {"topic": topic, "note": "QoS 1 PUBACK received; device confirmation needs an echo topic"})
        echo_topic = self.echo_topic_template.format(topic=point.topic)
        deadline = time.monotonic() + self.echo_timeout
        while time.monotonic() < deadline:
            for message in self.client.poll(timeout=max(0.05, deadline - time.monotonic())):
                if message.topic != echo_topic:
                    continue
                reading = self._to_reading(point, message)
                confirmed = abs(reading.value - float(value)) <= 1e-9
                return WriteResult(point_id, float(value), reading.value, confirmed,
                                   "device-echo" if confirmed else "device-echo-mismatch", reading.timestamp,
                                   {"topic": topic, "echo_topic": echo_topic})
        return WriteResult(point_id, float(value), None, False, "no-echo", now,
                           {"topic": topic, "echo_topic": echo_topic,
                            "note": "broker accepted the publish but the device did not echo the value"})
