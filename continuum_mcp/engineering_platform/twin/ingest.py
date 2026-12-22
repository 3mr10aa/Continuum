"""Ingestion pipeline: connector -> validated samples -> store -> alert rules."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from .alerts import AlertEngine, AlertEvent
from .connectors.base import ConnectionInfo, ConnectorError, Reading, TelemetryConnector, WriteResult
from .store import TimeSeriesStore

__all__ = ["SeriesSpec", "IngestReport", "TelemetryPipeline"]


@dataclass(frozen=True)
class SeriesSpec:
    series_id: str
    metric: str
    unit: str
    element_id: str | None = None

    def __post_init__(self):
        if not self.series_id.strip() or not self.metric.strip() or not self.unit.strip():
            raise ValueError("a series spec needs an id, metric and unit")


@dataclass
class IngestReport:
    protocol: str
    data_origin: str
    is_simulator: bool
    readings: int = 0
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    alerts: list[AlertEvent] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"protocol": self.protocol, "data_origin": self.data_origin, "simulator": self.is_simulator,
                "readings": self.readings, "accepted": self.accepted, "duplicates": self.duplicates,
                "rejected": self.rejected, "alerts": [alert.as_dict() for alert in self.alerts],
                "errors": list(self.errors), "started_at": self.started_at, "finished_at": self.finished_at}


class TelemetryPipeline:
    """One connector, one store, optional alert engine."""

    def __init__(self, store: TimeSeriesStore, connector: TelemetryConnector,
                 specs: Mapping[str, SeriesSpec] | None = None, *, alert_engine: AlertEngine | None = None,
                 source_label: str | None = None):
        self.store = store
        self.connector = connector
        self.specs = dict(specs or {})
        self.alert_engine = alert_engine
        self.source_label = source_label or connector.protocol
        self.info: ConnectionInfo | None = None

    def connect(self) -> ConnectionInfo:
        self.info = self.connector.connect()
        return self.info

    def disconnect(self) -> None:
        self.connector.disconnect()

    def _series_for(self, reading: Reading) -> SeriesSpec:
        spec = self.specs.get(reading.point_id)
        if spec is None:
            spec = SeriesSpec(f"{self.connector.protocol}:{reading.point_id}", reading.point_id, reading.unit)
            self.specs[reading.point_id] = spec
        if spec.unit != reading.unit:
            raise ConnectorError(
                f"reading {reading.point_id} reports unit {reading.unit!r} but series {spec.series_id} "
                f"is registered in {spec.unit!r}")
        self.store.register_series(spec.series_id, metric=spec.metric, unit=spec.unit,
                                   source=self.source_label, data_origin=self.connector.data_origin,
                                   element_id=spec.element_id)
        return spec

    def poll_once(self, now: datetime | None = None) -> IngestReport:
        started = datetime.now(timezone.utc).isoformat()
        report = IngestReport(protocol=self.connector.protocol, data_origin=self.connector.data_origin,
                              is_simulator=self.connector.is_simulator, started_at=started)
        try:
            readings = self.connector.read()
        except ConnectorError as exc:
            report.errors.append(str(exc))
            report.finished_at = datetime.now(timezone.utc).isoformat()
            return report
        report.readings = len(readings)
        samples: list[dict[str, Any]] = []
        for reading in readings:
            try:
                spec = self._series_for(reading)
            except ConnectorError as exc:
                report.errors.append(str(exc))
                report.rejected += 1
                continue
            samples.append({"series_id": spec.series_id, "timestamp": reading.timestamp,
                            "value": reading.value, "quality": reading.quality})
        if samples:
            try:
                write_report = self.store.write(samples, conflict="ignore")
                report.accepted = write_report.accepted
                report.duplicates = write_report.duplicates
                report.rejected += write_report.rejected
            except Exception as exc:  # a bad batch must not stop the loop
                report.errors.append(f"store write failed: {exc}")
        if self.alert_engine is not None:
            try:
                report.alerts = self.alert_engine.evaluate(now)
            except Exception as exc:
                report.errors.append(f"alert evaluation failed: {exc}")
        report.finished_at = datetime.now(timezone.utc).isoformat()
        return report

    def run(self, iterations: int = 1, interval_seconds: float = 0.0) -> list[IngestReport]:
        if iterations < 1:
            raise ValueError("iterations must be at least 1")
        reports: list[IngestReport] = []
        for index in range(iterations):
            reports.append(self.poll_once())
            if interval_seconds > 0 and index + 1 < iterations:
                time.sleep(interval_seconds)
        return reports

    def set_point(self, point_id: str, value: float) -> WriteResult:
        """Write to the device through the connector and record nothing as telemetry."""
        return self.connector.write(point_id, value)

    def describe(self) -> dict[str, Any]:
        payload = self.connector.describe()
        payload["source_label"] = self.source_label
        payload["series"] = {point_id: {"series_id": spec.series_id, "metric": spec.metric,
                                        "unit": spec.unit, "element_id": spec.element_id}
                             for point_id, spec in self.specs.items()}
        if self.info is not None:
            payload["connection"] = self.info.as_dict()
        return payload
