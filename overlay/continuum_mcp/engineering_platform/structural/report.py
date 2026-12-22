"""Step-by-step calculation record.

Every design routine in this package returns one of these. The point is that a
reviewer (or Amr, or a checking engineer) can follow each number back to the
equation and the clause that produced it, instead of trusting a total.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .references import reference as _structural_reference

_EXTRA_RESOLVERS: list = []


def register_reference_resolver(resolver) -> None:
    """Let another discipline (MEP) register its own reference list.

    The report validates every clause id it prints, so a typo cannot reach a
    calculation sheet; each discipline owns its code list and registers a
    resolver here instead of the two packages importing each other's data.
    """
    if resolver not in _EXTRA_RESOLVERS:
        _EXTRA_RESOLVERS.append(resolver)


def reference(ref_id: str):
    try:
        return _structural_reference(ref_id)
    except KeyError:
        pass
    for resolver in _EXTRA_RESOLVERS:
        try:
            return resolver(ref_id)
        except KeyError:
            continue
    raise KeyError(f"unknown reference id: {ref_id}")


@dataclass(frozen=True)
class CalcStep:
    id: str
    title_ar: str
    title_en: str
    formula: str
    substitution: str
    value: Any
    unit: str = ""
    reference: str = ""

    def __post_init__(self) -> None:
        if not self.id or not self.title_en:
            raise ValueError("a calculation step needs an id and a title")
        if self.reference:
            reference(self.reference)  # fail fast on a typo in a clause id

    def line(self) -> str:
        value = f"{self.value:,.4g}" if isinstance(self.value, (int, float)) else str(self.value)
        head = f"[{self.id}] {self.title_ar} / {self.title_en}"
        body = f"      {self.formula}"
        if self.substitution:
            body += f"  =  {self.substitution}"
        tail = f"      -> {value} {self.unit}".rstrip()
        ref = f"      ({self.reference})" if self.reference else ""
        return "\n".join(part for part in (head, body, tail, ref) if part)


@dataclass
class CalculationReport:
    title_ar: str
    title_en: str
    discipline: str
    code_editions: tuple[str, ...] = ()
    steps: list[CalcStep] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    status: str = "review_required"
    scope_note: str = ""

    def add(self, step: CalcStep) -> CalcStep:
        if any(s.id == step.id for s in self.steps):
            raise ValueError(f"duplicate calculation step id {step.id}")
        self.steps.append(step)
        return step

    def step(self, step_id: str, title_ar: str, title_en: str, formula: str,
             value: Any, unit: str = "", reference_id: str = "",
             substitution: str = "") -> CalcStep:
        """Record one step. ``value`` is positional; everything else is explicit."""
        return self.add(CalcStep(step_id, title_ar, title_en, formula, substitution,
                                 value, unit, reference_id))

    def finding(self, code: str, severity: str, message: str, reference_id: str = "") -> None:
        if severity not in {"error", "warning", "review", "info"}:
            raise ValueError(f"invalid finding severity {severity!r}")
        if reference_id:
            reference(reference_id)
        self.findings.append({"code": code, "severity": severity,
                              "message": message, "reference": reference_id})

    @property
    def errors(self) -> tuple[dict[str, Any], ...]:
        return tuple(f for f in self.findings if f["severity"] == "error")

    def to_text(self) -> str:
        lines = [f"== {self.title_ar} ==", f"== {self.title_en} ==",
                 f"discipline: {self.discipline}"]
        if self.code_editions:
            lines.append("codes: " + ", ".join(self.code_editions))
        if self.scope_note:
            lines.append(f"scope: {self.scope_note}")
        lines.append("")
        for step in self.steps:
            lines.append(step.line())
        if self.metrics:
            lines.append("")
            lines.append("-- key results --")
            for key, value in self.metrics.items():
                shown = f"{value:,.4g}" if isinstance(value, (int, float)) else str(value)
                lines.append(f"  {key}: {shown}")
        if self.findings:
            lines.append("")
            lines.append("-- findings --")
            for f in self.findings:
                ref = f" [{f['reference']}]" if f["reference"] else ""
                lines.append(f"  ({f['severity']}) {f['code']}: {f['message']}{ref}")
        lines.append("")
        lines.append(f"status: {self.status}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title_ar": self.title_ar,
            "title_en": self.title_en,
            "discipline": self.discipline,
            "code_editions": list(self.code_editions),
            "steps": [{"id": s.id, "title_ar": s.title_ar, "title_en": s.title_en,
                       "formula": s.formula, "substitution": s.substitution,
                       "value": s.value, "unit": s.unit, "reference": s.reference}
                      for s in self.steps],
            "findings": list(self.findings),
            "metrics": dict(self.metrics),
            "status": self.status,
            "scope_note": self.scope_note,
        }


def merge_reports(reports: Sequence[CalculationReport], title_ar: str, title_en: str,
                  discipline: str) -> CalculationReport:
    merged = CalculationReport(title_ar, title_en, discipline)
    for report in reports:
        for step in report.steps:
            merged.add(CalcStep(f"{report.discipline}:{step.id}", step.title_ar, step.title_en,
                                step.formula, step.substitution, step.value, step.unit,
                                step.reference))
        merged.findings.extend(report.findings)
    if any(r.status == "failed" for r in reports):
        merged.status = "failed"
    elif any(r.status == "review_required" for r in reports):
        merged.status = "review_required"
    else:
        merged.status = "checks_passed"
    return merged
