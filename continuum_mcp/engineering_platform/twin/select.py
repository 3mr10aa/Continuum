"""Choose a live connector when the endpoint answers, and say so when it does not.

The Digital Twin never pretends a simulated value came from a device. This
module probes the endpoint first: if it answers, the real protocol connector is
returned; if it does not, the caller gets the built-in plant model and a status
record that says the data is simulated and why.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .connectors.base import TelemetryConnector, tcp_probe
from .connectors.modbus import ModbusPoint, ModbusTcpClient, ModbusTelemetryConnector
from .connectors.mqtt import MqttClient, MqttPoint, MqttTelemetryConnector
from .connectors.opcua import OpcUaClient, OpcUaPoint, OpcUaTelemetryConnector
from .connectors.simulator import SIMULATOR_WARNING, SimulatedPlantConnector, SimulatedPoint

__all__ = ["ConnectorSelection", "select_connector"]


@dataclass(frozen=True)
class ConnectorSelection:
    connector: TelemetryConnector
    live: bool
    reason: str
    endpoint: str
    notes: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"protocol": self.connector.protocol, "live": self.live, "simulator": self.connector.is_simulator,
                "reason": self.reason, "endpoint": self.endpoint, "notes": dict(self.notes),
                "warning": None if self.live else SIMULATOR_WARNING}


def select_connector(*, protocol: str, host: str, port: int, points: Sequence[Any],
                     simulator_points: Sequence[SimulatedPoint] = (), timeout: float = 2.0,
                     opcua_path: str = "") -> ConnectorSelection:
    """Return a live connector when the endpoint answers, otherwise the labelled simulator."""
    if protocol not in ("mqtt", "opc-ua", "modbus-tcp"):
        raise ValueError("protocol must be mqtt, opc-ua or modbus-tcp")
    endpoint = f"{host}:{port}"
    if tcp_probe(host, port, timeout=timeout):
        if protocol == "mqtt":
            connector = MqttTelemetryConnector(MqttClient(host, port, timeout=max(timeout, 5.0)),
                                               [point for point in points if isinstance(point, MqttPoint)])
        elif protocol == "opc-ua":
            connector = OpcUaTelemetryConnector(
                OpcUaClient(host, port, endpoint_path=opcua_path, timeout=max(timeout, 5.0)),
                [point for point in points if isinstance(point, OpcUaPoint)])
        else:
            connector = ModbusTelemetryConnector(ModbusTcpClient(host, port, timeout=max(timeout, 3.0)),
                                                 [point for point in points if isinstance(point, ModbusPoint)])
        if not connector.points:
            raise ValueError(f"no {protocol} points were supplied for the live connector")
        return ConnectorSelection(connector, True, "endpoint answered a TCP connection", endpoint,
                                  {"probe": "tcp-connect", "probe_succeeded": True})
    if not simulator_points:
        raise ConnectionError(
            f"{protocol} endpoint {endpoint} did not answer and no simulator points were supplied")
    connector = SimulatedPlantConnector(simulator_points)
    return ConnectorSelection(connector, False, f"{protocol} endpoint {endpoint} did not answer", endpoint,
                              {"probe": "tcp-connect", "probe_succeeded": False, "warning": SIMULATOR_WARNING})
