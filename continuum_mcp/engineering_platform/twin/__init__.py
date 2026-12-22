"""Digital Twin: durable telemetry store, live protocol connectors, alerts and binding.

The store keeps every sample with its timestamp, unit, quality and origin, and
answers range queries, aggregations and gap questions. Connectors speak MQTT,
OPC UA and Modbus TCP over real sockets. When no endpoint answers, the
simulator is used and every value it produces is marked simulated.
"""
from .store import (AGGREGATE_FUNCTIONS, QUALITY_FLAGS, Sample, SampleConflictError, SeriesInfo,
                    TimeSeriesStore, WriteReport)
from .binding import AssetBinder, BindingIssue
from .alerts import (ALERT_RULE_TYPES, AlertEngine, AlertEvent, QualityRule, RateOfChangeRule, StalenessRule,
                     ThresholdRule)
from .ingest import IngestReport, SeriesSpec, TelemetryPipeline
from .select import ConnectorSelection, select_connector
from .connectors import (ConnectionInfo, ConnectorError, MqttClient, MqttError, MqttPoint, MqttTelemetryConnector,
                         ModbusError, ModbusPoint, ModbusTcpClient, ModbusTelemetryConnector, NodeId,
                         OpcUaClient, OpcUaError, OpcUaPoint, OpcUaTelemetryConnector, Reading,
                         SIMULATOR_WARNING, SimulatedPlantConnector, SimulatedPoint, TelemetryConnector,
                         WriteResult, tcp_probe)

__all__ = [
    "AGGREGATE_FUNCTIONS", "QUALITY_FLAGS", "Sample", "SampleConflictError", "SeriesInfo", "TimeSeriesStore",
    "WriteReport",
    "AssetBinder", "BindingIssue",
    "ALERT_RULE_TYPES", "AlertEngine", "AlertEvent", "QualityRule", "RateOfChangeRule", "StalenessRule",
    "ThresholdRule",
    "IngestReport", "SeriesSpec", "TelemetryPipeline", "ConnectorSelection", "select_connector",
    "ConnectionInfo", "ConnectorError", "MqttClient", "MqttError", "MqttPoint", "MqttTelemetryConnector",
    "ModbusError", "ModbusPoint", "ModbusTcpClient", "ModbusTelemetryConnector", "NodeId",
    "OpcUaClient", "OpcUaError", "OpcUaPoint", "OpcUaTelemetryConnector", "Reading",
    "SIMULATOR_WARNING", "SimulatedPlantConnector", "SimulatedPoint", "TelemetryConnector", "WriteResult",
    "tcp_probe",
]
