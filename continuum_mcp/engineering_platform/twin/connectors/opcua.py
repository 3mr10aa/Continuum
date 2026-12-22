"""OPC UA binary client (UA-TCP) with SecurityPolicy None, standard library only.

Implemented services: HEL/ACK, OpenSecureChannel, CreateSession, ActivateSession,
Read, Write and CloseSession over the OPC UA Binary encoding. NodeIds, Variants
and DataValues are encoded and decoded by this module.

Scope and honesty about it: this client runs an anonymous session with no
signing and no encryption (SecurityPolicy None, MessageSecurityMode None), which
is what test benches, simulators and many isolated plant networks expose. It
does not implement certificate-based security policies, subscriptions,
historical access, method calls or browsing.
"""
from __future__ import annotations

import os
import socket
import struct
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from .base import ConnectionInfo, ConnectorError, Reading, TelemetryConnector, WriteResult

__all__ = ["OpcUaError", "NodeId", "OpcUaClient", "OpcUaPoint", "OpcUaTelemetryConnector", "Variant"]

OPCUA_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
SECURITY_POLICY_NONE = "http://opcfoundation.org/UA/SecurityPolicy#None"
ATTRIBUTE_VALUE = 13

MSG_HEL, MSG_ACK, MSG_ERR, MSG_OPN, MSG_MSG, MSG_CLO = b"HEL", b"ACK", b"ERR", b"OPN", b"MSG", b"CLO"

SERVICE_OPEN_SECURE_CHANNEL = 446
SERVICE_CLOSE_SECURE_CHANNEL = 452
SERVICE_CREATE_SESSION = 461
SERVICE_ACTIVATE_SESSION = 467
SERVICE_CLOSE_SESSION = 473
SERVICE_READ = 631
SERVICE_WRITE = 673
SERVICE_FAULT = 397

STATUS_GOOD = 0
STATUS_MASKS = {
    0x80000000: "Bad", 0x40000000: "Uncertain", 0x00000000: "Good",
}
STATUS_NAMES = {
    0x80000000: "BadUnexpectedError",
    0x80130000: "BadNoCommunication",
    0x80340000: "BadNodeIdUnknown",
    0x80350000: "BadAttributeIdInvalid",
    0x803B0000: "BadIndexRangeInvalid",
    0x80740000: "BadTypeMismatch",
    0x80750000: "BadMethodInvalid",
    0x80200000: "BadSecureChannelIdInvalid",
    0x80250000: "BadSessionIdInvalid",
    0x80280000: "BadSessionNotActivated",
    0x80090000: "BadNothingToDo",
    0x80790000: "BadNotWritable",
    0x807A0000: "BadNotReadable",
}


class OpcUaError(ConnectorError):
    """An OPC UA service failed or the encoding was not what the server sent."""


def _status_text(code: int) -> str:
    if code in STATUS_NAMES:
        return STATUS_NAMES[code]
    masked = code & 0xFFFF0000
    if masked in STATUS_NAMES:
        return STATUS_NAMES[masked]
    severity = "Bad" if code & 0x80000000 else "Uncertain" if code & 0x40000000 else "Good"
    return f"{severity} 0x{code:08X}"


def _is_bad(code: int) -> bool:
    return bool(code & 0x80000000)


def _datetime_to_ticks(value: datetime) -> int:
    delta = value.astimezone(timezone.utc) - OPCUA_EPOCH
    return int(delta.total_seconds() * 10_000_000)


def _ticks_to_datetime(ticks: int) -> datetime:
    return OPCUA_EPOCH + timedelta(microseconds=ticks / 10)


@dataclass(frozen=True)
class NodeId:
    namespace: int
    identifier: int | str | bytes
    kind: str = "numeric"  # numeric | string | bytestring

    @classmethod
    def parse(cls, text: str) -> "NodeId":
        parts = {}
        for chunk in str(text).split(";"):
            if "=" not in chunk:
                raise OpcUaError(f"invalid NodeId: {text!r}")
            key, value = chunk.split("=", 1)
            parts[key.strip().lower()] = value.strip()
        namespace = int(parts.get("ns", 0))
        if "i" in parts:
            return cls(namespace, int(parts["i"]), "numeric")
        if "s" in parts:
            return cls(namespace, parts["s"], "string")
        if "b" in parts:
            return cls(namespace, parts["b"].encode(), "bytestring")
        raise OpcUaError(f"unsupported NodeId form: {text!r}")

    def __str__(self) -> str:
        if self.kind == "numeric":
            return f"ns={self.namespace};i={self.identifier}"
        if self.kind == "string":
            return f"ns={self.namespace};s={self.identifier}"
        return f"ns={self.namespace};b={self.identifier!r}"


@dataclass(frozen=True)
class Variant:
    value: Any
    type_id: int


TYPE_BOOLEAN, TYPE_SBYTE, TYPE_BYTE, TYPE_INT16, TYPE_UINT16 = 1, 2, 3, 4, 5
TYPE_INT32, TYPE_UINT32, TYPE_INT64, TYPE_UINT64 = 6, 7, 8, 9
TYPE_FLOAT, TYPE_DOUBLE, TYPE_STRING, TYPE_DATETIME = 10, 11, 12, 13
TYPE_GUID, TYPE_BYTESTRING, TYPE_XMLELEMENT, TYPE_NODEID = 14, 15, 16, 17
TYPE_EXPANDEDNODEID, TYPE_STATUSCODE, TYPE_QUALIFIEDNAME = 18, 19, 20
TYPE_LOCALIZEDTEXT, TYPE_EXTENSIONOBJECT, TYPE_DATAVALUE, TYPE_VARIANT, TYPE_DIAGNOSTICINFO = 21, 22, 23, 24, 25


class _Writer:
    def __init__(self) -> None:
        self.buffer = bytearray()

    def raw(self, data: bytes) -> "_Writer":
        self.buffer.extend(data)
        return self

    def u8(self, value: int) -> "_Writer":
        self.buffer.append(int(value) & 0xFF)
        return self

    def boolean(self, value: bool) -> "_Writer":
        return self.u8(1 if value else 0)

    def u16(self, value: int) -> "_Writer":
        self.buffer.extend(struct.pack("<H", int(value) & 0xFFFF))
        return self

    def u32(self, value: int) -> "_Writer":
        self.buffer.extend(struct.pack("<I", int(value) & 0xFFFFFFFF))
        return self

    def i32(self, value: int) -> "_Writer":
        self.buffer.extend(struct.pack("<i", int(value)))
        return self

    def i64(self, value: int) -> "_Writer":
        self.buffer.extend(struct.pack("<q", int(value)))
        return self

    def f32(self, value: float) -> "_Writer":
        self.buffer.extend(struct.pack("<f", float(value)))
        return self

    def f64(self, value: float) -> "_Writer":
        self.buffer.extend(struct.pack("<d", float(value)))
        return self

    def string(self, value: str | None) -> "_Writer":
        if value is None:
            return self.i32(-1)
        raw = value.encode("utf-8")
        self.i32(len(raw))
        self.buffer.extend(raw)
        return self

    def bytestring(self, value: bytes | None) -> "_Writer":
        if value is None:
            return self.i32(-1)
        self.i32(len(value))
        self.buffer.extend(value)
        return self

    def nodeid(self, node: NodeId | None) -> "_Writer":
        if node is None:
            self.u8(0x00).u8(0)
            return self
        if node.kind == "numeric" and 0 <= int(node.identifier) <= 0xFF and node.namespace == 0:
            self.u8(0x00).u8(int(node.identifier))
        elif node.kind == "numeric" and node.namespace < 256 and int(node.identifier) <= 0xFFFF:
            self.u8(0x01).u8(node.namespace).u16(int(node.identifier))
        elif node.kind == "numeric":
            self.u8(0x02).u16(node.namespace).u32(int(node.identifier))
        elif node.kind == "string":
            self.u8(0x03).u16(node.namespace).string(str(node.identifier))
        else:
            self.u8(0x05).u16(node.namespace).bytestring(bytes(node.identifier))
        return self

    def null_extension_object(self) -> "_Writer":
        self.nodeid(None)
        self.u8(0x00)
        return self

    def localized_text(self, text: str | None) -> "_Writer":
        if text is None:
            return self.u8(0x00)
        return self.u8(0x02).string(text)

    def bytes(self) -> bytes:
        return bytes(self.buffer)


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _take(self, count: int) -> bytes:
        if self.pos + count > len(self.data):
            raise OpcUaError("OPC UA message ended before the encoded structure did")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def u8(self) -> int:
        return self._take(1)[0]

    def boolean(self) -> bool:
        return bool(self.u8())

    def u16(self) -> int:
        return struct.unpack("<H", self._take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self._take(4))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self._take(4))[0]

    def i64(self) -> int:
        return struct.unpack("<q", self._take(8))[0]

    def f32(self) -> float:
        return struct.unpack("<f", self._take(4))[0]

    def f64(self) -> float:
        return struct.unpack("<d", self._take(8))[0]

    def string(self) -> str | None:
        length = self.i32()
        if length < 0:
            return None
        return self._take(length).decode("utf-8", errors="replace")

    def bytestring(self) -> bytes | None:
        length = self.i32()
        if length < 0:
            return None
        return self._take(length)

    def nodeid(self) -> NodeId | None:
        encoding = self.u8()
        kind = encoding & 0x0F
        if kind == 0x00:
            identifier = self.u8()
            return NodeId(0, identifier, "numeric") if identifier else None
        if kind == 0x01:
            namespace = self.u8()
            return NodeId(namespace, self.u16(), "numeric")
        if kind == 0x02:
            namespace = self.u16()
            return NodeId(namespace, self.u32(), "numeric")
        if kind == 0x03:
            namespace = self.u16()
            return NodeId(namespace, self.string() or "", "string")
        if kind == 0x04:
            namespace = self.u16()
            return NodeId(namespace, self._take(16), "guid")
        if kind == 0x05:
            namespace = self.u16()
            return NodeId(namespace, self.bytestring() or b"", "bytestring")
        raise OpcUaError(f"unsupported NodeId encoding 0x{encoding:02X}")

    def extension_object(self) -> tuple[NodeId | None, bytes | None]:
        type_id = self.nodeid()
        encoding = self.u8()
        if encoding == 0x00:
            return type_id, None
        if encoding == 0x01:
            length = self.i32()
            return type_id, self._take(length)
        if encoding == 0x02:
            self.string()
            return type_id, None
        raise OpcUaError(f"unsupported ExtensionObject encoding {encoding}")

    def diagnostic_info(self) -> dict[str, Any]:
        mask = self.u8()
        info: dict[str, Any] = {}
        if mask & 0x01:
            info["symbolic_id"] = self.i32()
        if mask & 0x02:
            info["namespace_uri"] = self.i32()
        if mask & 0x04:
            info["locale"] = self.i32()
        if mask & 0x08:
            info["localized_text"] = self.i32()
        if mask & 0x10:
            info["additional_info"] = self.string()
        if mask & 0x20:
            info["inner_status"] = self.u32()
        if mask & 0x40:
            info["inner"] = self.diagnostic_info()
        return info

    def localized_text(self) -> str | None:
        mask = self.u8()
        if mask & 0x01:
            self.string()  # locale
        return self.string() if mask & 0x02 else None

    def variant(self) -> Variant:
        encoding = self.u8()
        type_id = encoding & 0x3F
        is_array = bool(encoding & 0x80)
        if type_id == 0:
            return Variant(None, 0)
        if is_array:
            length = self.i32()
            if length < 0:
                return Variant(None, type_id)
            return Variant([self._scalar(type_id) for _ in range(length)], type_id)
        return Variant(self._scalar(type_id), type_id)

    def _scalar(self, type_id: int) -> Any:
        if type_id == TYPE_BOOLEAN:
            return self.boolean()
        if type_id == TYPE_SBYTE:
            return struct.unpack("<b", self._take(1))[0]
        if type_id == TYPE_BYTE:
            return self.u8()
        if type_id == TYPE_INT16:
            return struct.unpack("<h", self._take(2))[0]
        if type_id == TYPE_UINT16:
            return self.u16()
        if type_id == TYPE_INT32:
            return self.i32()
        if type_id == TYPE_UINT32:
            return self.u32()
        if type_id == TYPE_INT64:
            return self.i64()
        if type_id == TYPE_UINT64:
            return struct.unpack("<Q", self._take(8))[0]
        if type_id == TYPE_FLOAT:
            return self.f32()
        if type_id == TYPE_DOUBLE:
            return self.f64()
        if type_id == TYPE_STRING:
            return self.string()
        if type_id == TYPE_DATETIME:
            return _ticks_to_datetime(self.i64())
        if type_id == TYPE_GUID:
            return uuid.UUID(bytes_le=self._take(16))
        if type_id == TYPE_BYTESTRING:
            return self.bytestring()
        if type_id == TYPE_XMLELEMENT:
            return self.bytestring()
        if type_id == TYPE_NODEID:
            return self.nodeid()
        if type_id == TYPE_EXPANDEDNODEID:
            node = self.nodeid()
            self.u32()  # namespaceUri index
            self.u32()  # serverIndex
            return node
        if type_id == TYPE_STATUSCODE:
            return self.u32()
        if type_id == TYPE_QUALIFIEDNAME:
            self.u16()
            return self.string()
        if type_id == TYPE_LOCALIZEDTEXT:
            return self.localized_text()
        if type_id == TYPE_EXTENSIONOBJECT:
            type_node, body = self.extension_object()
            return {"type": str(type_node), "body": body}
        if type_id == TYPE_DATAVALUE:
            return self.datavalue()
        if type_id == TYPE_VARIANT:
            return self.variant()
        if type_id == TYPE_DIAGNOSTICINFO:
            return self.diagnostic_info()
        raise OpcUaError(f"unsupported Variant type id {type_id}")

    def datavalue(self) -> dict[str, Any]:
        mask = self.u8()
        result: dict[str, Any] = {"encoding_mask": mask}
        if mask & 0x01:
            variant = self.variant()
            result["value"] = variant.value
            result["type_id"] = variant.type_id
        if mask & 0x02:
            result["status"] = self.u32()
        if mask & 0x04:
            result["source_timestamp"] = _ticks_to_datetime(self.i64())
        if mask & 0x08:
            result["server_timestamp"] = _ticks_to_datetime(self.i64())
        if mask & 0x10:
            result["source_picoseconds"] = self.u16()
        if mask & 0x20:
            result["server_picoseconds"] = self.u16()
        return result

    def response_header(self) -> dict[str, Any]:
        timestamp = _ticks_to_datetime(self.i64())
        request_handle = self.u32()
        service_result = self.u32()
        diagnostics = self.diagnostic_info()
        string_table: list[str] = []
        count = self.i32()
        for _ in range(max(0, count)):
            string_table.append(self.string() or "")
        self.extension_object()
        return {"timestamp": timestamp, "request_handle": request_handle,
                "service_result": service_result, "diagnostics": diagnostics, "string_table": string_table}


def _service_type(service_id: int) -> bytes:
    """Service identifiers travel as a NodeId, not as a raw UInt32."""
    return _Writer().nodeid(NodeId(0, service_id, "numeric")).bytes()


def _encode_variant(value: Any) -> bytes:
    writer = _Writer()
    if isinstance(value, bool):
        writer.u8(TYPE_BOOLEAN).boolean(value)
    elif isinstance(value, int):
        if -2_147_483_648 <= value <= 2_147_483_647:
            writer.u8(TYPE_INT32).i32(value)
        else:
            writer.u8(TYPE_INT64).i64(value)
    elif isinstance(value, float):
        writer.u8(TYPE_DOUBLE).f64(value)
    elif isinstance(value, str):
        writer.u8(TYPE_STRING).string(value)
    elif isinstance(value, datetime):
        writer.u8(TYPE_DATETIME).i64(_datetime_to_ticks(value))
    else:
        raise OpcUaError(f"cannot encode Variant value of type {type(value).__name__}")
    return writer.bytes()


class OpcUaClient:
    """Synchronous OPC UA client: SecurityPolicy None, anonymous user."""

    def __init__(self, host: str, port: int = 4840, *, endpoint_path: str = "", timeout: float = 5.0,
                 session_name: str = "Continuum Digital Twin", application_uri: str = "urn:continuum:twin"):
        self.host = host
        self.port = int(port)
        self.endpoint_path = endpoint_path if endpoint_path.startswith("/") or not endpoint_path else "/" + endpoint_path
        self.timeout = float(timeout)
        self.session_name = session_name
        self.application_uri = application_uri
        self._socket: socket.socket | None = None
        self._channel_id = 0
        self._token_id = 0
        self._sequence = 0
        self._request_id = 0
        self._request_handle = 0
        self._session_id: NodeId | None = None
        self._auth_token: NodeId | None = None
        self._server_nonce: bytes = b""
        self.server_product: str = ""
        self.session_timeout: float = 0.0
        self.server_endpoints: list[dict[str, Any]] = []

    # -- transport -------------------------------------------------------
    @property
    def endpoint_url(self) -> str:
        return f"opc.tcp://{self.host}:{self.port}{self.endpoint_path}"

    @property
    def connected(self) -> bool:
        return self._socket is not None and self._auth_token is not None

    def _send_message(self, message_type: bytes, chunk: bytes, *, channel_id: int, token_id: int) -> None:
        assert self._socket is not None
        self._sequence = (self._sequence + 1) % 4_294_967_295
        self._request_id = (self._request_id + 1) % 4_294_967_295
        body = bytearray()
        body += struct.pack("<I", channel_id)
        if message_type == MSG_OPN:
            writer = _Writer()
            writer.string(SECURITY_POLICY_NONE).bytestring(None).bytestring(None)
            body += writer.bytes()
        elif message_type in (MSG_MSG, MSG_CLO):
            body += struct.pack("<I", token_id)
        body += struct.pack("<II", self._sequence, self._request_id)
        body += chunk
        header = message_type + b"F" + struct.pack("<I", 8 + len(body))
        try:
            self._socket.sendall(header + bytes(body))
        except OSError as exc:
            raise OpcUaError(f"send failed: {exc}") from None

    def _recv_exact(self, count: int) -> bytes:
        assert self._socket is not None
        data = bytearray()
        while len(data) < count:
            chunk = self._socket.recv(count - len(data))
            if not chunk:
                raise OpcUaError("server closed the OPC UA connection")
            data.extend(chunk)
        return bytes(data)

    def _read_message(self) -> tuple[bytes, bytes]:
        """Return (message type, payload body after the security and sequence headers)."""
        message_type = self._recv_exact(4)
        if message_type[:3] == MSG_ERR:
            size = struct.unpack("<I", self._recv_exact(4))[0]
            payload = self._recv_exact(size - 8)
            reader = _Reader(payload)
            code = reader.u32()
            reason = reader.string()
            raise OpcUaError(f"OPC UA error {_status_text(code)}: {reason}")
        size = struct.unpack("<I", self._recv_exact(4))[0]
        remaining = size - 8
        payload = self._recv_exact(remaining)
        kind = message_type[:3]
        if kind == MSG_ACK:
            return kind, payload
        reader = _Reader(payload)
        if kind == MSG_OPN:
            self._channel_id = reader.u32()
            reader.string()      # security policy uri
            reader.bytestring()  # sender certificate
            reader.bytestring()  # receiver certificate thumbprint
        elif kind in (MSG_MSG, MSG_CLO):
            reader.u32()         # secure channel id
            reader.u32()         # token id
        reader.u32()             # sequence number
        reader.u32()  # request id
        body = payload[reader.pos:]
        if message_type[3:4] == b"C":
            while True:
                follow_type = self._recv_exact(4)
                follow_size = struct.unpack("<I", self._recv_exact(4))[0]
                follow = self._recv_exact(follow_size - 8)
                follow_reader = _Reader(follow)
                follow_reader.u32()
                follow_reader.u32()
                follow_reader.u32()
                follow_reader.u32()
                body += follow[follow_reader.pos:]
                if follow_type[3:4] == b"F":
                    break
        return kind, body

    def connect(self) -> ConnectionInfo:
        try:
            self._socket = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self._socket.settimeout(self.timeout)
        except OSError as exc:
            raise OpcUaError(f"cannot reach OPC UA server {self.host}:{self.port}: {exc}") from None
        try:
            hello = _Writer().u32(0).u32(65535).u32(65535).u32(0).u32(0).string(self.endpoint_url).bytes()
            self._socket.sendall(MSG_HEL + b"F" + struct.pack("<I", 8 + len(hello)) + hello)
            kind, payload = self._read_message()
            if kind != MSG_ACK:
                raise OpcUaError(f"expected ACK, received {kind!r}")
            ack = _Reader(payload)
            protocol_version = ack.u32()
            receive_buffer = ack.u32()
            send_buffer = ack.u32()
            max_message = ack.u32()
            max_chunks = ack.u32()
            self._open_secure_channel()
            self._create_session()
            return ConnectionInfo(
                protocol="opc-ua", endpoint=self.endpoint_url,
                security="SecurityPolicy None (no signing, no encryption)",
                server_identity=self.server_product or self.endpoint_url,
                handshake={"protocol_version": protocol_version, "receive_buffer": receive_buffer,
                           "send_buffer": send_buffer, "max_message_size": max_message,
                           "max_chunk_count": max_chunks, "session_id": str(self._session_id),
                           "revised_session_timeout_ms": self.session_timeout,
                           "server_product": self.server_product})
        except Exception:
            self._close()
            raise

    def _open_secure_channel(self) -> None:
        self._sequence = 0
        self._request_id = 0
        body = _Writer()
        body.nodeid(None)      # null authentication token
        body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
        self._request_handle = 1
        body.u32(self._request_handle)
        body.u32(0)            # return diagnostics
        body.string(None)      # audit entry id
        body.u32(10000)        # timeout hint
        body.null_extension_object()
        body.u32(0)            # client protocol version
        body.i32(0)            # request type: Issue
        body.i32(1)            # security mode: None
        body.bytestring(b"")
        body.u32(3_600_000)    # requested lifetime
        chunk = _service_type(SERVICE_OPEN_SECURE_CHANNEL) + body.bytes()
        self._send_message(MSG_OPN, chunk, channel_id=0, token_id=0)
        _kind, payload = self._read_message()
        reader = _Reader(payload)
        type_id = reader.nodeid()
        if type_id is not None and int(type_id.identifier) == SERVICE_FAULT:
            header = reader.response_header()
            raise OpcUaError(f"OpenSecureChannel failed: {_status_text(header['service_result'])}")
        header = reader.response_header()
        if _is_bad(header["service_result"]):
            raise OpcUaError(f"OpenSecureChannel failed: {_status_text(header['service_result'])}")
        reader.u32()  # server protocol version
        self._channel_id = reader.u32()
        self._token_id = reader.u32()
        reader.i64()  # created at
        reader.u32()  # revised lifetime
        reader.bytestring()  # server nonce

    def _create_session(self) -> dict[str, Any]:
        body = _Writer()
        body.nodeid(None)
        body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
        self._request_handle += 1
        body.u32(self._request_handle)
        body.u32(0).string(None).u32(10000)
        body.null_extension_object()
        # ClientDescription
        body.string(self.application_uri)
        body.string("urn:continuum:engineering-platform")
        body.localized_text("Continuum Digital Twin")
        body.i32(1)  # ApplicationType: Client
        body.string(None)
        body.string(None)
        body.i32(-1)  # discovery urls
        body.string(self.endpoint_url)
        body.string(self.endpoint_url)
        body.string(self.session_name)
        body.bytestring(os.urandom(32))
        body.bytestring(None)
        body.f64(3_600_000.0)
        body.u32(0)
        chunk = _service_type(SERVICE_CREATE_SESSION) + body.bytes()
        self._send_message(MSG_MSG, chunk, channel_id=self._channel_id, token_id=self._token_id)
        reader = _Reader(self._read_service_response(SERVICE_CREATE_SESSION))
        header = reader.response_header()
        if _is_bad(header["service_result"]):
            raise OpcUaError(f"CreateSession failed: {_status_text(header['service_result'])}")
        self._session_id = reader.nodeid()
        self._auth_token = reader.nodeid()
        self.session_timeout = reader.f64()
        self._server_nonce = reader.bytestring() or b""
        reader.bytestring()  # server certificate
        endpoint_count = reader.i32()
        endpoints: list[dict[str, Any]] = []
        for _ in range(max(0, endpoint_count)):
            endpoint = self._read_wrapped_struct(reader, self._read_endpoint_description)
            if endpoint:
                endpoints.append(endpoint)
        certificate_count = reader.i32()
        for _ in range(max(0, certificate_count)):
            self._read_wrapped_struct(reader, self._read_signed_software_certificate)
        reader.string()   # signature algorithm
        reader.bytestring()
        reader.u32()      # max request message size
        self.server_endpoints = endpoints
        self._activate_session()
        return {"session_id": str(self._session_id)}

    @staticmethod
    def _read_wrapped_struct(reader: _Reader, parser) -> dict[str, Any] | None:
        """Read a struct some servers wrap in an ExtensionObject and others send bare."""
        start = reader.pos
        if reader.pos < len(reader.data) and reader.data[reader.pos] in (0x00, 0x01, 0x02, 0x03, 0x04, 0x05):
            try:
                _type_node, body = reader.extension_object()
                if body:
                    return parser(_Reader(body))
            except OpcUaError:
                pass
            reader.pos = start
        return parser(reader)

    @staticmethod
    def _read_endpoint_description(reader: _Reader) -> dict[str, Any]:
        endpoint: dict[str, Any] = {}
        endpoint["endpoint_url"] = reader.string()
        endpoint["application_uri"] = reader.string()
        endpoint["product_uri"] = reader.string()
        endpoint["application_name"] = reader.localized_text()
        endpoint["application_type"] = reader.i32()
        reader.string()  # gateway server uri
        reader.string()  # discovery profile uri
        urls = reader.i32()
        for _ in range(max(0, urls)):
            reader.string()
        endpoint["server_certificate_bytes"] = len(reader.bytestring() or b"")
        endpoint["security_mode"] = reader.i32()
        endpoint["security_policy_uri"] = reader.string()
        tokens = reader.i32()
        for _ in range(max(0, tokens)):
            reader.string()  # policy id
            reader.i32()     # token type
            reader.string()  # issued token type
            reader.string()  # issuer endpoint url
            reader.string()  # security policy uri
        endpoint["transport_profile_uri"] = reader.string()
        endpoint["security_level"] = reader.u8()
        return endpoint

    @staticmethod
    def _read_signed_software_certificate(reader: _Reader) -> dict[str, Any]:
        return {"certificate_data_bytes": len(reader.bytestring() or b""),
                "signature_bytes": len(reader.bytestring() or b"")}

    def _activate_session(self) -> None:
        body = _Writer()
        body.nodeid(self._auth_token)
        body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
        self._request_handle += 1
        body.u32(self._request_handle)
        body.u32(0).string(None).u32(10000)
        body.null_extension_object()
        body.string(None)    # client signature algorithm
        body.bytestring(None)
        body.i32(-1)         # client software certificates
        body.i32(-1)         # locale ids
        # UserIdentityToken: AnonymousIdentityToken
        token = _Writer().string("anonymous").bytes()
        body.nodeid(NodeId(0, 321, "numeric"))
        body.u8(0x01)
        body.i32(len(token))
        body.raw(token)
        body.string(None)    # user token signature algorithm
        body.bytestring(None)
        chunk = _service_type(SERVICE_ACTIVATE_SESSION) + body.bytes()
        self._send_message(MSG_MSG, chunk, channel_id=self._channel_id, token_id=self._token_id)
        reader = _Reader(self._read_service_response(SERVICE_ACTIVATE_SESSION))
        header = reader.response_header()
        if _is_bad(header["service_result"]):
            raise OpcUaError(f"ActivateSession failed: {_status_text(header['service_result'])}")
        self._server_nonce = reader.bytestring() or self._server_nonce
        results = reader.i32()
        for _ in range(max(0, results)):
            code = reader.u32()
            if _is_bad(code):
                raise OpcUaError(f"ActivateSession result: {_status_text(code)}")

    def _read_service_response(self, expected_service: int) -> bytes:
        """Read one message and return the response body after the type NodeId."""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            kind, payload = self._read_message()
            if kind not in (MSG_MSG,):
                continue
            reader = _Reader(payload)
            type_id = reader.nodeid()
            if type_id is None:
                raise OpcUaError("response has no service type")
            if int(type_id.identifier) == SERVICE_FAULT:
                header = reader.response_header()
                raise OpcUaError(f"service fault: {_status_text(header['service_result'])}")
            return payload[reader.pos:]
        raise OpcUaError("timed out waiting for an OPC UA service response")

    # -- services --------------------------------------------------------
    def read(self, nodes: Sequence[str | NodeId], *, timestamps: str = "source") -> list[dict[str, Any]]:
        node_ids = [node if isinstance(node, NodeId) else NodeId.parse(node) for node in nodes]
        body = _Writer()
        body.nodeid(self._auth_token)
        body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
        self._request_handle += 1
        body.u32(self._request_handle)
        body.u32(0).string(None).u32(10000)
        body.null_extension_object()
        body.f64(0.0)
        body.i32({"source": 0, "server": 1, "both": 2, "neither": 3}[timestamps])
        body.i32(len(node_ids))
        for node in node_ids:
            body.nodeid(node)
            body.u32(ATTRIBUTE_VALUE)
            body.string(None)     # index range
            body.u16(0).string(None)  # data encoding QualifiedName
        chunk = _service_type(SERVICE_READ) + body.bytes()
        self._send_message(MSG_MSG, chunk, channel_id=self._channel_id, token_id=self._token_id)
        reader = _Reader(self._read_service_response(SERVICE_READ))
        header = reader.response_header()
        if _is_bad(header["service_result"]):
            raise OpcUaError(f"Read failed: {_status_text(header['service_result'])}")
        count = reader.i32()
        values = [reader.datavalue() for _ in range(max(0, count))]
        return values

    def write(self, node: str | NodeId, value: Any) -> dict[str, Any]:
        node_id = node if isinstance(node, NodeId) else NodeId.parse(node)
        body = _Writer()
        body.nodeid(self._auth_token)
        body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
        self._request_handle += 1
        body.u32(self._request_handle)
        body.u32(0).string(None).u32(10000)
        body.null_extension_object()
        body.i32(1)
        body.nodeid(node_id)
        body.u32(ATTRIBUTE_VALUE)
        body.string(None)
        body.u8(0x01)                     # DataValue encoding mask: value present
        body.raw(_encode_variant(value))
        chunk = _service_type(SERVICE_WRITE) + body.bytes()
        self._send_message(MSG_MSG, chunk, channel_id=self._channel_id, token_id=self._token_id)
        reader = _Reader(self._read_service_response(SERVICE_WRITE))
        header = reader.response_header()
        if _is_bad(header["service_result"]):
            raise OpcUaError(f"Write failed: {_status_text(header['service_result'])}")
        count = reader.i32()
        results = [reader.u32() for _ in range(max(0, count))]
        status = results[0] if results else STATUS_GOOD
        if _is_bad(status):
            raise OpcUaError(f"Write to {node_id} rejected: {_status_text(status)}")
        return {"node_id": str(node_id), "status": status, "status_text": _status_text(status)}

    def read_value(self, node: str | NodeId) -> tuple[Any, datetime]:
        result = self.read([node])[0]
        if "status" in result and _is_bad(result["status"]):
            raise OpcUaError(f"Read of {node} failed: {_status_text(result['status'])}")
        timestamp = result.get("source_timestamp") or result.get("server_timestamp") or datetime.now(timezone.utc)
        return result.get("value"), timestamp

    def disconnect(self) -> None:
        if self._socket is None:
            return
        try:
            if self._auth_token is not None:
                body = _Writer()
                body.nodeid(self._auth_token)
                body.i64(_datetime_to_ticks(datetime.now(timezone.utc)))
                self._request_handle += 1
                body.u32(self._request_handle)
                body.u32(0).string(None).u32(5000)
                body.null_extension_object()
                body.boolean(True)  # delete subscriptions
                chunk = _service_type(SERVICE_CLOSE_SESSION) + body.bytes()
                self._send_message(MSG_MSG, chunk, channel_id=self._channel_id, token_id=self._token_id)
                self._read_service_response(SERVICE_CLOSE_SESSION)
        except (OpcUaError, OSError):
            pass
        finally:
            self._close()

    def _close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None
        self._auth_token = None
        self._session_id = None


@dataclass(frozen=True)
class OpcUaPoint:
    point_id: str
    node_id: str
    unit: str
    scale: float = 1.0
    offset: float = 0.0
    writable: bool = False

    def __post_init__(self):
        NodeId.parse(self.node_id)
        if self.scale == 0:
            raise ValueError("scale cannot be zero")


class OpcUaTelemetryConnector(TelemetryConnector):
    protocol = "opc-ua"
    is_simulator = False

    def __init__(self, client: OpcUaClient, points: Sequence[OpcUaPoint]):
        self.client = client
        self.points = {point.point_id: point for point in points}
        if len(self.points) != len(points):
            raise ValueError("OPC UA point ids must be unique")
        self._info: ConnectionInfo | None = None

    @property
    def connected(self) -> bool:
        return self.client.connected

    def connect(self) -> ConnectionInfo:
        info = self.client.connect()
        # Reading one point proves the session works, not just the TCP socket.
        first = next(iter(self.points.values()))
        value, _timestamp = self.client.read_value(first.node_id)
        self._info = ConnectionInfo(protocol=info.protocol, endpoint=info.endpoint, security=info.security,
                                    server_identity=info.server_identity,
                                    handshake={**dict(info.handshake), "probe_point": first.point_id,
                                               "probe_value": value})
        return self._info

    def disconnect(self) -> None:
        self.client.disconnect()

    def read(self, points: Sequence[str] | None = None) -> list[Reading]:
        wanted = set(points) if points else None
        selected = [point for point in self.points.values() if wanted is None or point.point_id in wanted]
        if not selected:
            return []
        results = self.client.read([point.node_id for point in selected])
        readings: list[Reading] = []
        for point, result in zip(selected, results):
            if "status" in result and _is_bad(result["status"]):
                raise OpcUaError(f"read of {point.node_id} failed: {_status_text(result['status'])}")
            raw_value = result.get("value")
            if raw_value is None:
                raise OpcUaError(f"node {point.node_id} returned no value")
            timestamp = result.get("source_timestamp") or result.get("server_timestamp") or datetime.now(timezone.utc)
            readings.append(Reading(point.point_id, float(raw_value) * point.scale + point.offset, point.unit,
                                    timestamp, "good", raw=raw_value))
        return readings

    def write(self, point_id: str, value: float) -> WriteResult:
        point = self.points.get(point_id)
        if point is None:
            raise KeyError(f"unknown OPC UA point: {point_id}")
        if not point.writable:
            raise OpcUaError(f"point {point_id} is configured read-only")
        raw = (float(value) - point.offset) / point.scale
        result = self.client.write(point.node_id, raw)
        now = datetime.now(timezone.utc)
        try:
            confirmed_raw, timestamp = self.client.read_value(point.node_id)
            confirmed = float(confirmed_raw) * point.scale + point.offset
            verified = abs(confirmed - float(value)) <= max(1e-6, abs(float(value)) * 1e-6)
            return WriteResult(point_id, float(value), confirmed, verified,
                               "read-back" if verified else "read-back-mismatch", timestamp,
                               {"node_id": point.node_id, "status": result["status_text"]})
        except OpcUaError as exc:
            return WriteResult(point_id, float(value), None, False, "write-acknowledged-no-readback", now,
                               {"node_id": point.node_id, "error": str(exc)})
