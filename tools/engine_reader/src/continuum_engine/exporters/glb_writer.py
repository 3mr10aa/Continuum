from __future__ import annotations

from pathlib import Path
import trimesh


def export_glb(scene: trimesh.Scene, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    scene.export(path, file_type="glb")
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError("لم ينتج تصدير GLB ملفًا صالحًا.")
    return path
