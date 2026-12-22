from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScaleCalibration:
    mm_per_pixel: float
    measured_pixel_distance: float
    known_distance_mm: float
    relative_uncertainty: float | None = None


def calibrate_scale(pixel_distance: float, known_distance_mm: float,
                    *, relative_uncertainty: float | None = None) -> ScaleCalibration:
    """Calibrate an orthographic raster using one known length; perspective must be rectified first."""
    if not math.isfinite(pixel_distance) or not math.isfinite(known_distance_mm):
        raise ValueError("calibration inputs must be finite")
    if pixel_distance <= 0 or known_distance_mm <= 0:
        raise ValueError("pixel and known distances must be positive")
    if relative_uncertainty is not None and not 0 <= relative_uncertainty < 1:
        raise ValueError("relative_uncertainty must be between 0 and 1")
    return ScaleCalibration(known_distance_mm / pixel_distance,
                            pixel_distance, known_distance_mm, relative_uncertainty)
