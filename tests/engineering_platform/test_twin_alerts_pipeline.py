"""Alerts, element binding and the ingestion pipeline (simulator clearly labelled)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from continuum_mcp.engineering_platform.twin import (
    AlertEngine, AssetBinder, ConnectorError, QualityRule, RateOfChangeRule, Reading, SeriesSpec, StalenessRule,
    TelemetryPipeline, ThresholdRule, TimeSeriesStore, SimulatedPlantConnector, SimulatedPoint, SIMULATOR_WARNING)
from continuum_mcp.engineering_platform.twin.connectors.base import ConnectionInfo, TelemetryConnector, WriteResult

T0 = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc)


def _store(tmp_path, series=("pump1.pressure",)):
    store = TimeSeriesStore(tmp_path / "twin.db")
    for series_id in series:
        store.register_series(series_id, metric="pressure", unit="bar", source="test")
    return store


def _feed(store, values, series_id="pump1.pressure", step=60, start_index=0):
    store.write([{"series_id": series_id,
                  "timestamp": T0 + timedelta(seconds=(start_index + index) * step), "value": value}
                 for index, value in enumerate(values)])


def test_threshold_alert_fires_once_and_resolves(tmp_path):
    store = _store(tmp_path)
    rule = ThresholdRule("R1", "pump1.pressure", "above", 5.0, hysteresis=0.2)
    engine = AlertEngine(store, [rule])
    _feed(store, [4.0, 4.5])
    assert engine.evaluate(T0 + timedelta(minutes=1)) == []
    _feed(store, [5.5], start_index=2)
    events = engine.evaluate(T0 + timedelta(minutes=2))
    assert [event.state for event in events] == ["firing"]
    assert events[0].value == pytest.approx(5.5)
    assert engine.evaluate(T0 + timedelta(minutes=2)) == []  # no repeat while it stays firing
    _feed(store, [4.9], start_index=3)  # inside the hysteresis band: still firing
    assert engine.evaluate(T0 + timedelta(minutes=3)) == []
    _feed(store, [4.7], start_index=4)
    resolved = engine.evaluate(T0 + timedelta(minutes=4))
    assert [event.state for event in resolved] == ["resolved"]
    assert store.alert_state("R1")["state"] == "ok"


def test_threshold_hold_time_delays_the_alert(tmp_path):
    store = _store(tmp_path)
    rule = ThresholdRule("R2", "pump1.pressure", "below", 2.0, for_seconds=120)
    engine = AlertEngine(store, [rule])
    _feed(store, [1.5])
    assert engine.evaluate(T0) == []
    assert store.alert_state("R2")["state"] == "pending"
    assert engine.evaluate(T0 + timedelta(seconds=60)) == []
    events = engine.evaluate(T0 + timedelta(seconds=130))
    assert [event.state for event in events] == ["firing"]


def test_outside_rule_needs_an_upper_bound():
    with pytest.raises(ValueError, match="upper bound"):
        ThresholdRule("R", "s", "outside", 1.0)


def test_staleness_rule_uses_sample_age(tmp_path):
    store = _store(tmp_path)
    engine = AlertEngine(store, [StalenessRule("S1", "pump1.pressure", max_age_seconds=300)])
    _feed(store, [4.0])
    assert engine.evaluate(T0 + timedelta(seconds=100)) == []
    events = engine.evaluate(T0 + timedelta(seconds=400))
    assert [event.state for event in events] == ["firing"]
    assert events[0].evidence["age_seconds"] == pytest.approx(400)


def test_quality_rule_fires_on_bad_samples(tmp_path):
    store = _store(tmp_path)
    engine = AlertEngine(store, [QualityRule("Q1", "pump1.pressure", ("bad",))])
    store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.0, "quality": "bad"}])
    events = engine.evaluate(T0 + timedelta(seconds=10))
    assert [event.state for event in events] == ["firing"]
    store.write([{"series_id": "pump1.pressure", "timestamp": T0 + timedelta(seconds=20), "value": 4.1}])
    resolved = engine.evaluate(T0 + timedelta(seconds=30))
    assert [event.state for event in resolved] == ["resolved"]


def test_rate_of_change_rule(tmp_path):
    store = _store(tmp_path)
    engine = AlertEngine(store, [RateOfChangeRule("V1", "pump1.pressure", max_change_per_minute=0.5,
                                                  window_seconds=300)])
    _feed(store, [4.0, 4.1, 4.2], step=60)
    assert engine.evaluate(T0 + timedelta(minutes=2)) == []
    _feed(store, [9.0], start_index=3)
    events = engine.evaluate(T0 + timedelta(minutes=3))
    assert [event.state for event in events] == ["firing"]
    assert events[0].value > 0.5


def test_duplicate_rule_ids_are_rejected(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="duplicate alert rule"):
        AlertEngine(store, [ThresholdRule("R", "s", "above", 1.0), ThresholdRule("R", "s", "below", 0.0)])


def test_binder_validates_against_model_elements(tmp_path):
    store = _store(tmp_path, series=("pump1.pressure", "pump1.temperature"))
    binder = AssetBinder(store, {"PMP-1", "PMP-2"})
    binder.bind("pump1.pressure", "PMP-1")
    with pytest.raises(KeyError, match="unknown BIM element"):
        binder.bind("pump1.temperature", "PMP-9")
    issues = binder.validate()
    assert any(issue.code == "SERIES_UNBOUND" for issue in issues)
    coverage = binder.coverage()
    assert coverage["bound_series"] == 1
    assert coverage["elements_without_series"] == ["PMP-2"]


class _FakeLiveConnector(TelemetryConnector):
    protocol = "fake-live"
    is_simulator = False

    def __init__(self, readings):
        self._readings = readings
        self._connected = False

    @property
    def connected(self):
        return self._connected

    def connect(self):
        self._connected = True
        return ConnectionInfo(protocol=self.protocol, endpoint="fake://plant", security="none",
                              server_identity="fake device")

    def disconnect(self):
        self._connected = False

    def read(self, points=None):
        return list(self._readings)

    def write(self, point_id, value):
        return WriteResult(point_id, value, value, True, "fake", datetime.now(timezone.utc))


def test_pipeline_stores_live_readings_with_element_binding(tmp_path):
    store = _store(tmp_path, series=())
    connector = _FakeLiveConnector([Reading("pump1.pressure", 4.4, "bar", T0, "good")])
    specs = {"pump1.pressure": SeriesSpec("plant.pump1.pressure", "pressure", "bar", "PMP-1")}
    pipeline = TelemetryPipeline(store, connector, specs)
    pipeline.connect()
    report = pipeline.poll_once()
    assert report.accepted == 1 and report.data_origin == "live" and not report.is_simulator
    info = store.series("plant.pump1.pressure")
    assert info.element_id == "PMP-1" and info.data_origin == "live"
    assert store.latest("plant.pump1.pressure").value == pytest.approx(4.4)


def test_pipeline_reports_a_unit_mismatch_instead_of_storing_it(tmp_path):
    store = _store(tmp_path, series=())
    connector = _FakeLiveConnector([Reading("pump1.pressure", 440.0, "kPa", T0)])
    specs = {"pump1.pressure": SeriesSpec("plant.pump1.pressure", "pressure", "bar")}
    pipeline = TelemetryPipeline(store, connector, specs)
    pipeline.connect()
    report = pipeline.poll_once()
    assert report.accepted == 0
    assert any("unit" in error for error in report.errors)


def test_simulator_is_labelled_everywhere(tmp_path):
    store = _store(tmp_path, series=())
    connector = SimulatedPlantConnector([
        SimulatedPoint("pump1.pressure", "bar", 4.5, 0.0, 10.0, 0.4),
        SimulatedPoint("pump1.temperature", "degC", 60.0, 0.0, 120.0, 1.0, writable=False),
    ], seed=7)
    describe = connector.describe()
    assert describe["simulator"] is True
    assert describe["warning"] == SIMULATOR_WARNING
    assert "SIMULATED" in SIMULATOR_WARNING
    engine = AlertEngine(store, [ThresholdRule("SIM-1", "simulator:pump1.pressure", "above", 9.99)])
    pipeline = TelemetryPipeline(store, connector, alert_engine=engine)
    info = pipeline.connect()
    assert info.data_origin == "simulator"
    report = pipeline.poll_once()
    assert report.is_simulator is True and report.data_origin == "simulator"
    assert report.accepted == 2
    assert store.series("simulator:pump1.pressure").data_origin == "simulator"
    stored = store.latest("simulator:pump1.pressure")
    assert stored is not None
    assert 0.0 <= stored.value <= 10.0
    with pytest.raises(ConnectorError, match="read-only"):
        pipeline.set_point("pump1.temperature", 70.0)


def test_pipeline_run_loops_and_collects_reports(tmp_path):
    store = _store(tmp_path, series=())
    connector = SimulatedPlantConnector([SimulatedPoint("pump1.pressure", "bar", 4.0)], seed=3)
    pipeline = TelemetryPipeline(store, connector)
    pipeline.connect()
    reports = pipeline.run(iterations=3)
    assert len(reports) == 3
    assert all(report.accepted == 1 for report in reports)
    assert store.count("simulator:pump1.pressure") == 3


def test_connector_selection_falls_back_to_a_labelled_simulator():
    from continuum_mcp.engineering_platform.twin import select_connector

    selection = select_connector(protocol="modbus-tcp", host="127.0.0.1", port=1,
                                 points=[], simulator_points=[SimulatedPoint("pump1.pressure", "bar", 4.0)],
                                 timeout=0.5)
    assert selection.live is False
    assert selection.connector.is_simulator is True
    payload = selection.as_dict()
    assert payload["simulator"] is True and payload["warning"]
    assert "did not answer" in payload["reason"]


def test_connector_selection_returns_the_live_connector_when_the_endpoint_answers(modbus_server):
    from continuum_mcp.engineering_platform.twin import ModbusPoint, select_connector

    selection = select_connector(protocol="modbus-tcp", host=modbus_server["host"], port=modbus_server["port"],
                                 points=[ModbusPoint("tank.level", 1, "mm", "holding", "uint16")], timeout=2.0)
    assert selection.live is True
    assert selection.connector.is_simulator is False
    info = selection.connector.connect()
    assert info.data_origin == "live"
    selection.connector.disconnect()


def test_connector_selection_requires_simulator_points_when_offline():
    from continuum_mcp.engineering_platform.twin import select_connector

    with pytest.raises(ConnectionError, match="did not answer"):
        select_connector(protocol="mqtt", host="127.0.0.1", port=1, points=[], timeout=0.5)
