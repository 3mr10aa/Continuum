from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import trimesh

from .exporters.glb_writer import export_glb
from .exporters.obj_writer import export_obj
from .geometry.mesh_builder import build_element
from .models import QAReport
from .qa import validate_project, validate_scene
from .models import AcceptanceStatus
from .reporting import write_report


def load_project(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("ملف المشروع يجب أن يحتوي على JSON object")
    return data


def build_project(project: dict[str, Any], output_dir: str | Path) -> dict[str, Any]:
    output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    preflight = validate_project(project)
    if preflight.status == AcceptanceStatus.REJECTED.value:
        write_report(preflight, output_dir / "preflight-report")
        rejected_acceptance = {
            "status": AcceptanceStatus.REJECTED.value,
            "meaning": "تم رفض البناء قبل توليد المجسمات بسبب أخطاء preflight.",
            "preflight_status": preflight.status,
            "scene_status": None,
            "fidelity": preflight.metrics.get("fidelity", {"enabled": False}),
            "decision_log": project.get("decision_log", []),
            "no_silent_repairs": True,
            "automatic_approval": False,
            "outputs": {},
            "blocking_issues": [issue.__dict__ if hasattr(issue, "__dict__") else {
                "code": issue.code, "severity": issue.severity, "message": issue.message,
                "element_id": issue.element_id, "evidence": issue.evidence,
            } for issue in preflight.issues if issue.severity == "error"],
        }
        (output_dir / "acceptance-report.json").write_text(
            json.dumps(rejected_acceptance, ensure_ascii=False, indent=2), encoding="utf-8")
        raise ValueError("رفض البناء: راجع preflight-report.json وacceptance-report.json")

    scene = trimesh.Scene()
    for i, element in enumerate(project.get("elements", [])):
        meshes = build_element(element)
        for j, mesh in enumerate(meshes):
            mesh.metadata["element_type"] = element["type"]
            mesh.metadata["element_id"] = element.get("id", f"element-{i}")
            mesh.metadata["source_ref"] = element.get("source_ref")
            scene.add_geometry(mesh, geom_name=f"{element.get('id', f'element-{i}')}-{j}")

    scene_qa = validate_scene(scene)
    glb_path = export_glb(scene, output_dir / "model.glb")
    obj_path = export_obj(scene, output_dir / "model.obj")
    write_report(scene_qa, output_dir / "qa-report")
    preflight_path = output_dir / "preflight-report.json"
    preflight_path.write_text(
        json.dumps(preflight.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    if preflight.status == AcceptanceStatus.REJECTED.value or scene_qa.status == AcceptanceStatus.REJECTED.value:
        final_status = AcceptanceStatus.REJECTED.value
    elif preflight.status == AcceptanceStatus.REVIEW_REQUIRED.value or scene_qa.status == AcceptanceStatus.REVIEW_REQUIRED.value:
        final_status = AcceptanceStatus.REVIEW_REQUIRED.value
    else:
        final_status = AcceptanceStatus.GEOMETRY_CHECKS_PASSED.value
    acceptance = {
        "status": final_status,
        "meaning": "GEOMETRY_CHECKS_PASSED تعني اجتياز الفحوص المحددة فقط، ولا تعني التطابق مع المصدر أو الاعتماد الهندسي.",
        "preflight_status": preflight.status,
        "scene_status": scene_qa.status,
        "fidelity": preflight.metrics.get("fidelity", {"enabled": False}),
        "decision_log": project.get("decision_log", []),
        "no_silent_repairs": True,
        "certainty_policy": ["observed", "derived", "inferred", "assumed", "approved"],
        "automatic_approval": False,
        "outputs": {"glb": str(glb_path), "obj": str(obj_path)},
        "limitations": [
            "فحص watertight/topology لا يثبت مطابقة النموذج للمخطط.",
            "لا يوجد اعتماد تلقائي لأي عنصر inferred أو assumed.",
            "يجب توفير reference_geometry وحدود Fidelity صريحة لاختبار المطابقة.",
        ],
    }
    acceptance_path = output_dir / "acceptance-report.json"
    acceptance_path.write_text(json.dumps(acceptance, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"glb": str(glb_path), "obj": str(obj_path), "qa_status": scene_qa.status,
            "preflight_status": preflight.status, "acceptance_status": final_status,
            "acceptance_report": str(acceptance_path),
            "qa": scene_qa.to_dict(), "preflight": preflight.to_dict(),
            "acceptance": acceptance}
