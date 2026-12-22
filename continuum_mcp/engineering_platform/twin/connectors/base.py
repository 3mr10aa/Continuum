"""Connector contract shared by every Digital Twin protocol client."""
from __future__ import annotations

import socket
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

__all__ = ["ConnectorError", "ConnectorNotConnected", "Reading", "WriteResult", "ConnectionInfo",
           "TelemetryConnector", "tcp_probe"]


class ConnectorError(RuntimeError):
    """A live connection could not be established, kept or used."""


class ConnectorNotConnected(ConnectorError):
    """The connector was used before connect() succeeded."""


@dataclass(frozen=True)
class Reading:
    point_id: str
    value: float
    unit: str
    timestamp: datetime
    quality: str = "good"
    raw: Any = None

    def __post_init__(self):
        if not self.point_id.strip():
            raise ValueError("reading requires a point id")
        if not self.unit.strip():
            raise ValueError(f"reading {self.point_id} requires a unit")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("reading timestamp must be timezone-aware")


@dataclass(frozen=True)
class WriteResult:
    point_id: str
    requested: float
    confirmed: float | None
    verified: bool
    confirmation: str
    timestamp: datetime
    detail: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"point_id": self.point_id, "requested": self.requested, "confirmed": self.confirmed,
                "verified": self.verified, "confirmation": self.confirmation,
                "timestamp": self.timestamp.isoformat(), "detail": dict(self.detail)}


@dataclass(frozen=True)
class ConnectionInfo:
    protocol: str
    endpoint: str
    security: str
    server_identity: str
    data_origin: str = "live"
    handshake: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"protocol": self.protocol, "endpoint": self.endpoint, "security": self.security,
                "server_identity": self.server_identity, "data_origin": self.data_origin,
                "handshake": dict(self.handshake)}


class TelemetryConnector(ABC):
    """A protocol client that reads and writes real points on a real endpoint."""

    protocol: str = "abstract"
    is_simulator: bool = False

    @abstractmethod
    def connect(self) -> ConnectionInfo: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def read(self, points: Sequence[str] | None = None) -> list[Reading]: ...

    @abstractmethod
    def write(self, point_id: str, value: float) -> WriteResult: ...

    @property
    @abstractmethod
    def connected(self) -> bool: ...

    @property
    def data_origin(self) -> str:
        return "simulator" if self.is_simulator else "live"

    def describe(self) -> dict[str, Any]:
        return {"protocol": self.protocol, "simulator": self.is_simulator, "data_origin": self.data_origin,
                "connected": self.connected}

    @staticmethod
    def now() -> datetime:
        return datetime.now(timezone.utc)


def tcp_probe(host: str, port: int, timeout: float = 2.0) -> bool:
    """True when a TCP connection can be opened; used to choose live vs simulator honestly."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False
