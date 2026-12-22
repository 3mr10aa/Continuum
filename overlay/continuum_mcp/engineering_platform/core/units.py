"""Dimension-aware unit conversion. Unknown units never acquire a guessed scale."""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite

LENGTH_TO_MM = {
    "mm":1.0, "millimeter":1.0, "millimetre":1.0,
    "cm":10.0, "centimeter":10.0, "centimetre":10.0,
    "m":1000.0, "meter":1000.0, "metre":1000.0,
    "km":1_000_000.0, "in":25.4, "inch":25.4, "inches":25.4,
    "ft":304.8, "foot":304.8, "feet":304.8,
    "yd":914.4, "yard":914.4,
    "us_survey_ft":1200_000.0/3937.0,
}

@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str
    dimension: str
    def __post_init__(self):
        if not isfinite(self.value): raise ValueError("quantity value must be finite")
        if not self.unit or not self.dimension: raise ValueError("quantity unit and dimension are required")


def length_factor_to_mm(unit: str) -> float:
    key=unit.strip().lower()
    if key not in LENGTH_TO_MM: raise ValueError(f"unsupported or unknown length unit: {unit!r}")
    return LENGTH_TO_MM[key]


def convert_length(value: float, source_unit: str, target_unit: str) -> float:
    if not isfinite(value): raise ValueError("length must be finite")
    return value*length_factor_to_mm(source_unit)/length_factor_to_mm(target_unit)


def convert_area(value: float, source_unit: str, target_unit: str) -> float:
    if not isfinite(value): raise ValueError("area must be finite")
    ratio=length_factor_to_mm(source_unit)/length_factor_to_mm(target_unit)
    return value*ratio*ratio


def convert_volume(value: float, source_unit: str, target_unit: str) -> float:
    if not isfinite(value): raise ValueError("volume must be finite")
    ratio=length_factor_to_mm(source_unit)/length_factor_to_mm(target_unit)
    return value*ratio**3
