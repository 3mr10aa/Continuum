from __future__ import annotations

from pathlib import Path
import trimesh


def export_obj(scene: trimesh.Scene, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    exported = scene.export(file_type="obj")
    if isinstance(exported, bytes):
        path.write_bytes(exported)
    elif isinstance(exported, str):
        path.write_text(exported, encoding="utf-8")
    elif isinstance(exported, dict):
        # OBJ may carry companion MTL files; preserve each asset next to the OBJ.
        for name, content in exported.items():
            target = path.parent / name
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(str(content), encoding="utf-8")
        if not path.exists():
            raise RuntimeError("لم ينتج Trimesh ملف OBJ في المخرجات.")
    else:
        raise RuntimeError(f"نوع مخرجات OBJ غير مدعوم: {type(exported).__name__}")
    return path
