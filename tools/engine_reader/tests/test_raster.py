from pathlib import Path
import cv2
import numpy as np
from continuum_engine.ingest.image_reader import read_raster_candidates


def test_raster_candidates_keep_unknown_semantics(tmp_path):
    image = np.full((300, 400), 255, dtype=np.uint8)
    cv2.line(image, (40, 40), (350, 40), 0, 3)
    cv2.line(image, (40, 40), (40, 260), 0, 3)
    path = tmp_path / "plan.png"
    assert cv2.imwrite(str(path), image)
    doc = read_raster_candidates(path, mm_per_pixel=2.0)
    assert len(doc.entities) > 0
    assert all(e.attributes["semantic_class"] == "unknown" for e in doc.entities)
    assert doc.source_unit.value == "mm"
