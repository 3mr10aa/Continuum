from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from ..models import EntityKind, PlanDocument, PlanEntity, SourceRef, Unit, source_name


def read_raster_candidates(
    path: str | Path,
    *,
    mm_per_pixel: float | None = None,
    canny_low: int = 50,
    canny_high: int = 150,
    min_line_length_px: int = 25,
    max_line_gap_px: int = 5,
) -> PlanDocument:
    """Extract raw line candidates only. This is not semantic wall/court recognition."""
    path = Path(path)
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError(f"تعذر فتح الصورة: {path}")
    if mm_per_pixel is not None and mm_per_pixel <= 0:
        raise ValueError("mm_per_pixel يجب أن يكون أكبر من الصفر")

    blurred = cv2.GaussianBlur(image, (3, 3), 0)
    edges = cv2.Canny(blurred, canny_low, canny_high, apertureSize=3)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=40,
                            minLineLength=min_line_length_px, maxLineGap=max_line_gap_px)
    scale = float(mm_per_pixel) if mm_per_pixel is not None else 1.0
    entities: list[PlanEntity] = []
    if lines is not None:
        for i, line in enumerate(lines[:, 0, :]):
            x1, y1, x2, y2 = [float(v) for v in line]
            # Convert image's top-left origin into a Cartesian y-up coordinate system.
            h = float(image.shape[0])
            pts = [[x1 * scale, (h - y1) * scale], [x2 * scale, (h - y2) * scale]]
            entities.append(PlanEntity(
                kind=EntityKind.LINE,
                source=SourceRef(file=source_name(path), entity_id=f"raster-line-{i}",
                                 layer="UNCLASSIFIED_RASTER_CANDIDATE",
                                 pixel_bbox=[min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]),
                points=pts,
                attributes={"confidence": None, "semantic_class": "unknown",
                            "requires_review": True, "raw_pixel_length": float(np.hypot(x2-x1, y2-y1))},
            ))

    warnings = [
        "استخراج الخطوط من الصورة ينتج مرشحات بصرية فقط، ولا يثبت أنها حوائط أو محاور أو تجهيزات.",
        "لم يُنفذ OCR أو فهم دلالي أو استنتاج سماكات؛ يجب مراجعة المرشحات بشريًا.",
    ]
    if mm_per_pixel is None:
        warnings.append("لم تُحدد معايرة مم/بكسل؛ الإحداثيات الحالية بالبكسل وليست أبعادًا هندسية.")
    return PlanDocument(
        source_file=str(path), source_format="raster-candidates",
        source_unit=Unit.MM if mm_per_pixel is not None else Unit.PIXEL,
        entities=entities, warnings=warnings,
        metadata={"width_px": int(image.shape[1]), "height_px": int(image.shape[0]),
                  "mm_per_pixel": mm_per_pixel, "candidate_count": len(entities)},
    )
