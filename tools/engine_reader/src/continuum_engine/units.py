from __future__ import annotations

from .models import UNIT_TO_MM, Unit


def to_mm(value: float, unit: Unit) -> float:
    if unit not in UNIT_TO_MM:
        raise ValueError(f"لا يمكن تحويل الوحدة {unit.value} إلى مم دون معايرة صريحة")
    return float(value) * UNIT_TO_MM[unit]


def unit_from_dxf_insunits(code: int) -> Unit:
    mapping = {1: Unit.IN, 2: Unit.FT, 4: Unit.MM, 5: Unit.CM, 6: Unit.M}
    return mapping.get(int(code), Unit.UNITLESS)
