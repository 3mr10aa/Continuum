"""Alert rules over stored telemetry: thresholds, rate of change, staleness, quality.

Rules are evaluated against what is in the store, so an alert can only fire on
data that actually arrived. State (ok / pending / firing) is persisted, and an
event is written only when the state changes, which keeps the log readable.

Threshold rules support a hold time (``for_seconds``) and hysteresis so a value
sitting on the limit does not chatter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .store import Sample, TimeSeriesStore

__all__ = ["ThresholdRule", "RateOfChangeRule", "StalenessRule", "QualityRule", "AlertEvent", "AlertEngine",
           "ALERT_RULE_TYPES"]


@dataclass(frozen=True)
class ThresholdRule:
    rule_id: str
    series_id: str
    direction: str
    threshold: float
    upper: float | None = None
    hysteresis: float = 0.0
    for_seconds: float = 0.0
    severity: str = "warning"
    message: str = ""
    lookback_seconds: float = 3600.0

    def __post_init__(self):
        if not self.rule_id.strip() or not self.series_id.strip():
            raise ValueError("threshold rule requires a rule id and a series id")
        if self.direction not in ("above", "below", "outside"):
            raise ValueError("threshold direction must be above, below or outside")
        if self.direction == "outside" and self.upper is None:
            raise ValueError("an outside rule requires an upper bound")
        if self.upper is not None and self.upper <= self.threshold:
            raise ValueError("upper bound must exceed the lower bound")
        if self.hysteresis < 0 or self.for_seconds < 0 or self.lookback_seconds <= 0:
            raise ValueError("hysteresis and hold time cannot be negative; lookback must be positive")


@dataclass(frozen=True)
class RateOfChangeRule:
    rule_id: str
    series_id: str
    max_change_per_minute: float
    window_seconds: float = 300.0
    severity: str = "warning"
    message: str = ""

    def __post_init__(self):
        if not self.rule_id.strip() or not self.series_id.strip():
            raise ValueError("rate rule requires a rule id and a series id")
        if self.max_change_per_minute <= 0:
            raise ValueError("maximum change per minute must be positive")
        if self.window_seconds <= 0:
            raise ValueError("rate window must be positive")


@dataclass(frozen=True)
class StalenessRule:
    rule_id: str
    series_id: str
    max_age_seconds: float
    severity: str = "critical"
    message: str = ""

    def __post_init__(self):
        if not self.rule_id.strip() or not self.series_id.strip():
            raise ValueError("staleness rule requires a rule id and a series id")
        if self.max_age_seconds <= 0:
            raise ValueError("maximum age must be positive")


@dataclass(frozen=True)
class QualityRule:
    rule_id: str
    series_id: str
    unacceptable: tuple[str, ...] = ("bad",)
    severity: str = "warning"
    message: str = ""

    def __post_init__(self):
        if not self.rule_id.strip() or not self.series_id.strip():
            raise ValueError("quality rule requires a rule id and a series id")
        if not self.unacceptable:
            raise ValueError("quality rule requires at least one unacceptable quality flag")


ALERT_RULE_TYPES = (ThresholdRule, RateOfChangeRule, StalenessRule, QualityRule)


@dataclass(frozen=True)
class AlertEvent:
    rule_id: str
    series_id: str
    state: str
    severity: str
    message: str
    value: float | None
    threshold: float | None
    timestamp: datetime
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"rule_id": self.rule_id, "series_id": self.series_id, "state": self.state,
                "severity": self.severity, "message": self.message, "value": self.value,
                "threshold": self.threshold, "timestamp": self.timestamp.isoformat(),
                "evidence": dict(self.evidence)}


class AlertEngine:
    """Evaluates rules against the store and persists state transitions."""

    def __init__(self, store: TimeSeriesStore, rules: Sequence[Any]):
        self.store = store
        self.rules = list(rules)
        seen: set[str] = set()
        for rule in self.rules:
            if not isinstance(rule, ALERT_RULE_TYPES):
                raise TypeError(f"unsupported alert rule: {type(rule).__name__}")
            if rule.rule_id in seen:
                raise ValueError(f"duplicate alert rule id: {rule.rule_id}")
            seen.add(rule.rule_id)

    def evaluate(self, now: datetime | None = None) -> list[AlertEvent]:
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        events: list[AlertEvent] = []
        for rule in self.rules:
            event = self._evaluate_rule(rule, now)
            if event is not None:
                events.append(event)
        return events

    # -- per rule --------------------------------------------------------
    def _evaluate_rule(self, rule: Any, now: datetime) -> AlertEvent | None:
        previous = self.store.alert_state(rule.rule_id) or {"state": "ok", "pending_since": None,
                                                            "since": now.isoformat()}
        state = previous["state"]
        pending_since = previous.get("pending_since")
        active, relaxed, value, evidence = self._condition(rule, now, state)
        event_state: str | None = None
        if active is None:
            self.store.record_alert_state(rule.rule_id, state=state, since=previous["since"],
                                          pending_since=pending_since, last_value=value,
                                          last_ts=evidence.get("sample_timestamp"))
            return None
        if state == "firing":
            if not relaxed:
                state = "ok"
                pending_since = None
                event_state = "resolved"
        else:
            if active:
                hold = getattr(rule, "for_seconds", 0.0)
                if hold and hold > 0:
                    if pending_since is None:
                        pending_since = now.isoformat()
                        state = "pending"
                    elif (now - datetime.fromisoformat(pending_since)).total_seconds() >= hold:
                        state = "firing"
                        event_state = "firing"
                    else:
                        state = "pending"
                else:
                    state = "firing"
                    event_state = "firing"
            else:
                state = "ok"
                pending_since = None
        threshold = self._threshold_of(rule)
        message = rule.message or self._default_message(rule, state, value, threshold)
        event = None
        if event_state is not None:
            event = AlertEvent(rule.rule_id, rule.series_id, event_state, rule.severity, message,
                               value, threshold, now, evidence)
            self.store.record_alert_event(rule_id=rule.rule_id, series_id=rule.series_id, state=event_state,
                                          severity=rule.severity, message=message, value=value,
                                          threshold=threshold, ts=now.isoformat(), evidence=evidence)
        since = previous["since"] if state == previous["state"] else now.isoformat()
        self.store.record_alert_state(rule.rule_id, state=state, since=since, pending_since=pending_since,
                                      last_value=value, last_ts=evidence.get("sample_timestamp"))
        return event

    @staticmethod
    def _threshold_of(rule: Any) -> float | None:
        if isinstance(rule, ThresholdRule):
            return rule.threshold
        if isinstance(rule, RateOfChangeRule):
            return rule.max_change_per_minute
        if isinstance(rule, StalenessRule):
            return rule.max_age_seconds
        return None

    @staticmethod
    def _default_message(rule: Any, state: str, value: float | None, threshold: float | None) -> str:
        if isinstance(rule, ThresholdRule):
            return (f"{rule.series_id} is {state}: value {value} against {rule.direction} "
                    f"limit {threshold}" + (f" (upper {rule.upper})" if rule.upper is not None else ""))
        if isinstance(rule, RateOfChangeRule):
            return f"{rule.series_id} rate of change {value} per minute against limit {threshold}"
        if isinstance(rule, StalenessRule):
            return f"{rule.series_id} has no fresh sample: age {value}s against limit {threshold}s"
        return f"{rule.series_id} quality is unacceptable ({state})"

    def _latest(self, series_id: str, now: datetime, lookback_seconds: float) -> Sample | None:
        return self.store.latest(series_id, before=now)

    def _condition(self, rule: Any, now: datetime,
                   state: str) -> tuple[bool | None, bool, float | None, dict[str, Any]]:
        if isinstance(rule, StalenessRule):
            sample = self.store.latest(rule.series_id, before=now)
            if sample is None:
                return True, True, None, {"reason": "no_samples_at_all"}
            age = (now - sample.timestamp).total_seconds()
            evidence = {"age_seconds": age, "sample_timestamp": sample.timestamp.isoformat(),
                        "sample_value": sample.value}
            return age > rule.max_age_seconds, age > rule.max_age_seconds, age, evidence
        if isinstance(rule, QualityRule):
            sample = self.store.latest(rule.series_id, before=now)
            if sample is None:
                return None, False, None, {"reason": "no_data"}
            active = sample.quality in rule.unacceptable
            return active, active, sample.value, {"quality": sample.quality,
                                                  "sample_timestamp": sample.timestamp.isoformat()}
        if isinstance(rule, RateOfChangeRule):
            latest = self.store.latest(rule.series_id, before=now)
            if latest is None:
                return None, False, None, {"reason": "no_data"}
            window_start = now - timedelta(seconds=rule.window_seconds)
            samples = self.store.query(rule.series_id, start=window_start, end=now)
            if len(samples) < 2:
                return None, False, None, {"reason": "not_enough_samples_in_window"}
            first, last = samples[0], samples[-1]
            minutes = (last.timestamp - first.timestamp).total_seconds() / 60.0
            if minutes <= 0:
                return None, False, None, {"reason": "window_has_no_duration"}
            slope = (last.value - first.value) / minutes
            active = abs(slope) > rule.max_change_per_minute
            relaxed = abs(slope) > rule.max_change_per_minute * 0.9
            evidence = {"slope_per_minute": slope, "window_seconds": rule.window_seconds,
                        "first": first.value, "last": last.value,
                        "sample_timestamp": last.timestamp.isoformat()}
            return active, relaxed, slope, evidence
        sample = self.store.latest(rule.series_id, before=now)
        if sample is None:
            return None, False, None, {"reason": "no_data"}
        value = sample.value
        evidence = {"sample_timestamp": sample.timestamp.isoformat(), "quality": sample.quality}
        if rule.direction == "above":
            active = value > rule.threshold
            relaxed = value > rule.threshold - rule.hysteresis
        elif rule.direction == "below":
            active = value < rule.threshold
            relaxed = value < rule.threshold + rule.hysteresis
        else:
            active = value > float(rule.upper) or value < rule.threshold
            relaxed = value > float(rule.upper) - rule.hysteresis or value < rule.threshold + rule.hysteresis
        return active, relaxed, value, evidence
