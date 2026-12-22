"""Unified aggregate joining the auditable engineering foundation and BIM semantics.

This is an explicit integration boundary, not a hidden merge. FoundationProject
remains the source for provenance, geometry records, coordinate frames and ground
models; BIMModel remains the source for typed BIM semantics and system topology.
The aggregate validates cross-references and persists both in one canonical snapshot.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from .contracts import canonical_digest
from .foundation import FoundationProject, Dimension
from .bim_domain import BIMModel


class UnifiedEngineeringProject:
    schema = "continuum-unified-project/1"

    def __init__(self, foundation: FoundationProject, bim: BIMModel):
        if not isinstance(foundation, FoundationProject):
            raise TypeError("foundation must be a FoundationProject")
        if not isinstance(bim, BIMModel):
            raise TypeError("bim must be a BIMModel")
        self.foundation = foundation
        self.bim = bim
        self.element_bindings: dict[str, str] = {}
        self.revision = 0

    @property
    def id(self) -> str:
        return self.foundation.id

    def bind_element(self, bim_element_id: str, engineering_element_id: str) -> None:
        """Bind one BIM object to one source element; many BIM objects may refine one source element."""
        if bim_element_id not in self.bim.elements:
            raise KeyError(f"unknown BIM element: {bim_element_id}")
        if engineering_element_id not in self.foundation.graph.elements:
            raise KeyError(f"unknown engineering element: {engineering_element_id}")
        existing = self.element_bindings.get(bim_element_id)
        if existing is not None and existing != engineering_element_id:
            raise ValueError(f"BIM element {bim_element_id} is already bound to {existing}")
        if existing == engineering_element_id:
            raise ValueError("duplicate element binding")
        self.element_bindings[bim_element_id] = engineering_element_id
        self.revision += 1

    def unbind_element(self, bim_element_id: str) -> None:
        if bim_element_id not in self.element_bindings:
            raise KeyError(f"BIM element is not bound: {bim_element_id}")
        del self.element_bindings[bim_element_id]
        self.revision += 1

    @staticmethod
    def _issue(code: str, subject: str, message: str) -> dict[str, str]:
        return {"code": code, "subject": subject, "message": message}

    def validate(self, *, require_all_bindings: bool = True) -> dict[str, Any]:
        issues: list[dict[str, str]] = []
        foundation_report = self.foundation.validate()
        bim_report = self.bim.validate()
        for issue in foundation_report["issues"]:
            issues.append(self._issue("FOUNDATION_" + issue["code"], issue.get("message", ""),
                                      "FoundationProject: " + issue.get("message", "")))
        for error in bim_report["errors"]:
            issues.append(self._issue("BIM_" + error["code"], error.get("subject", ""),
                                      "BIMModel: " + error.get("message", "")))

        if self.foundation.id != self.bim.project_id:
            issues.append(self._issue("PROJECT_ID_MISMATCH", self.id,
                f"foundation={self.foundation.id!r}; bim={self.bim.project_id!r}"))

        foundation_unit_mm = self.foundation.model.units.to_mm
        try:
            bim_unit = self.bim.unit_registry.get(self.bim.units)
            bim_unit_mm = bim_unit.to_si * 1000.0
            if bim_unit.dimension != Dimension(length=1):
                raise ValueError("BIM model units are not a length unit")
            if foundation_unit_mm is None or abs(foundation_unit_mm - bim_unit_mm) > max(1e-9, abs(foundation_unit_mm or 0) * 1e-9):
                issues.append(self._issue("PROJECT_LENGTH_UNIT_MISMATCH", self.id,
                    f"foundation={foundation_unit_mm!r} mm/unit; bim={bim_unit_mm!r} mm/unit"))
        except ValueError as exc:
            issues.append(self._issue("PROJECT_LENGTH_UNIT_INVALID", self.id, str(exc)))

        matching_sites = [site for site in self.foundation.model.sites.values()
            if site.reference_frame.horizontal_crs == self.bim.horizontal_crs
            and site.reference_frame.vertical_datum == self.bim.vertical_datum]
        if not matching_sites:
            issues.append(self._issue("PROJECT_SPATIAL_REFERENCE_MISMATCH", self.id,
                "No FoundationProject site matches the BIM horizontal CRS and vertical datum."))

        unknown_sources = self.bim.source_refs - set(self.foundation.sources)
        for source_id in sorted(unknown_sources):
            issues.append(self._issue("BIM_SOURCE_NOT_IN_FOUNDATION", source_id,
                                      "BIM source is not registered in FoundationProject."))

        known_frames = set(self.foundation.spatial.frames)
        for frame_id in sorted(self.bim.reference_frame_ids - known_frames):
            issues.append(self._issue("BIM_REFERENCE_FRAME_NOT_IN_FOUNDATION", frame_id,
                                      "BIM reference frame is not registered in FoundationProject."))

        foundation_geometry_ids = {geometry.id for geometry in self.foundation.geometry_records.values()}
        for geometry_id in sorted(self.bim.geometry_refs - foundation_geometry_ids):
            issues.append(self._issue("BIM_GEOMETRY_NOT_IN_FOUNDATION", geometry_id,
                                      "BIM geometry reference has no matching Foundation GeometryRecord."))

        if require_all_bindings:
            for bim_element_id in sorted(set(self.bim.elements) - set(self.element_bindings)):
                issues.append(self._issue("BIM_ELEMENT_BINDING_MISSING", bim_element_id,
                                          "BIM element has no bound Foundation engineering element."))

        for bim_id, engineering_id in self.element_bindings.items():
            bim_element = self.bim.elements.get(bim_id)
            engineering_element = self.foundation.graph.elements.get(engineering_id)
            if bim_element is None or engineering_element is None:
                issues.append(self._issue("ELEMENT_BINDING_ENDPOINT_MISSING", bim_id,
                                          f"engineering_element={engineering_id}"))
                continue
            bim_type = self.bim.types.get(bim_element.type_id)
            if bim_type is not None and bim_type.discipline.casefold() != getattr(engineering_element.discipline, "value", str(engineering_element.discipline)).casefold():
                issues.append(self._issue("ELEMENT_DISCIPLINE_MISMATCH", bim_id,
                    f"foundation={getattr(engineering_element.discipline, 'value', engineering_element.discipline)}; bim={bim_type.discipline}"))
            missing_evidence = {e.source_id for e in engineering_element.evidence} - set(bim_element.source_refs)
            if missing_evidence:
                issues.append(self._issue("ELEMENT_EVIDENCE_NOT_SHARED", bim_id,
                    "Foundation element evidence is absent from BIM element sources: " + ",".join(sorted(missing_evidence))))
            foundation_geometry = self.foundation.geometry_records.get(engineering_id)
            if bim_element.geometry_ref is not None:
                if foundation_geometry is None:
                    issues.append(self._issue("BOUND_ELEMENT_GEOMETRY_MISSING", bim_id,
                                              "BIM element references geometry but Foundation has no geometry record."))
                elif foundation_geometry.id != bim_element.geometry_ref:
                    issues.append(self._issue("BOUND_ELEMENT_GEOMETRY_MISMATCH", bim_id,
                        f"bim={bim_element.geometry_ref}; foundation={foundation_geometry.id}"))

        # Align the shared spatial objects by stable ID. Space/Zone are BIM-native
        # containers; Site/Building/Storey must also exist in the foundation hierarchy.
        for spatial in self.bim.spatial.values():
            if spatial.kind.value == "site":
                foundation_site = self.foundation.model.sites.get(spatial.id)
                if foundation_site is None:
                    issues.append(self._issue("BIM_SITE_NOT_IN_FOUNDATION", spatial.id, "Site container is not present in FoundationProject."))
                elif (foundation_site.reference_frame.horizontal_crs != self.bim.horizontal_crs or
                      foundation_site.reference_frame.vertical_datum != self.bim.vertical_datum):
                    issues.append(self._issue("BIM_SITE_SPATIAL_REFERENCE_MISMATCH", spatial.id,
                        f"foundation={foundation_site.reference_frame.horizontal_crs}/{foundation_site.reference_frame.vertical_datum}; "
                        f"bim={self.bim.horizontal_crs}/{self.bim.vertical_datum}"))
            elif spatial.kind.value == "building":
                building = self.foundation.model.buildings.get(spatial.id)
                if building is None:
                    issues.append(self._issue("BIM_BUILDING_NOT_IN_FOUNDATION", spatial.id, "Building is not present in FoundationProject."))
                elif building.site_id != spatial.parent_id:
                    issues.append(self._issue("BIM_BUILDING_SITE_MISMATCH", spatial.id,
                                              f"foundation={building.site_id}; bim={spatial.parent_id}"))
            elif spatial.kind.value == "storey":
                level = self.foundation.model.levels.get(spatial.id)
                if level is None:
                    issues.append(self._issue("BIM_STOREY_NOT_IN_FOUNDATION", spatial.id, "Storey has no matching Foundation ProjectLevel."))
                else:
                    matching_building = any(spatial.id in building.level_ids and building.id == spatial.parent_id
                                             for building in self.foundation.model.buildings.values())
                    if not matching_building:
                        issues.append(self._issue("BIM_STOREY_BUILDING_MISMATCH", spatial.id,
                                                  "Storey parent does not match a Foundation building level assignment."))

        return {"valid": not issues, "project_id": self.id,
                "revision": self.revision, "foundation_revision": self.foundation.revision,
                "bim_revision": self.bim.revision,
                "counts": {"bim_elements": len(self.bim.elements),
                           "mapped_elements": len(self.element_bindings),
                           "foundation_elements": len(self.foundation.graph.elements),
                           "shared_sources": len(self.bim.source_refs & set(self.foundation.sources)),
                           "shared_geometries": len(self.bim.geometry_refs & foundation_geometry_ids)},
                "issues": issues}

    def _payload(self) -> dict[str, Any]:
        return {"schema": self.schema, "foundation": self.foundation.snapshot(),
                "bim": self.bim.canonical_dict(),
                "element_bindings": [{"bim_element_id": key, "engineering_element_id": self.element_bindings[key]}
                                      for key in sorted(self.element_bindings)],
                "revision": self.revision}

    def snapshot(self) -> dict[str, Any]:
        payload = self._payload()
        payload["content_digest"] = canonical_digest(payload)
        return payload

    def digest(self) -> str:
        return canonical_digest(self._payload())

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any], *, require_valid: bool = True) -> "UnifiedEngineeringProject":
        if not isinstance(snapshot, Mapping) or snapshot.get("schema") != cls.schema:
            raise ValueError("unsupported or malformed unified project snapshot schema")
        payload = dict(snapshot)
        stored_digest = payload.pop("content_digest", None)
        if stored_digest is not None and canonical_digest(payload) != stored_digest:
            raise ValueError("unified project snapshot content digest mismatch")
        foundation = FoundationProject.from_snapshot(snapshot["foundation"], require_valid=require_valid)
        bim = BIMModel.from_canonical_dict(snapshot["bim"], require_valid=require_valid)
        result = cls(foundation, bim)
        for item in snapshot.get("element_bindings", ()):
            result.bind_element(item["bim_element_id"], item["engineering_element_id"])
        result.revision = int(snapshot.get("revision", result.revision))
        if require_valid:
            report = result.validate()
            if not report["valid"]:
                raise ValueError("unified project snapshot failed validation: " + "; ".join(
                    f"{item['code']}={item['message']}" for item in report["issues"]))
        return result


class UnifiedProjectRepository:
    """Transactional SQLite repository for the complete foundation + BIM aggregate."""

    def __init__(self, project_store):
        from .store import ProjectStore
        if not isinstance(project_store, ProjectStore):
            raise TypeError("project_store must be a ProjectStore instance")
        self.store = project_store

    @staticmethod
    def _require_valid(project: UnifiedEngineeringProject) -> None:
        if not isinstance(project, UnifiedEngineeringProject):
            raise TypeError("project must be a UnifiedEngineeringProject")
        report = project.validate()
        if not report["valid"]:
            raise ValueError(f"cannot persist invalid unified project: {report['issues']}")

    def create(self, project: UnifiedEngineeringProject, name: str) -> int:
        if not name or not name.strip():
            raise ValueError("project name is required")
        self._require_valid(project)
        self.store.create_project(project.id, name, project.snapshot())
        return 0

    def commit(self, project: UnifiedEngineeringProject, *, expected_revision: int,
               event_id: str, actor_id: str, reason: str,
               subject_ids: Iterable[str] | None = None,
               before: Any = None, after: Any = None,
               evidence_refs: Iterable[str] = (),
               event_type: str = "unified_project_update") -> int:
        self._require_valid(project)
        subjects = (project.id,) if subject_ids is None else tuple(subject_ids)
        if not subjects:
            raise ValueError("at least one event subject id is required")
        known_subjects = ({project.id} | set(project.bim.elements) | set(project.bim.types) |
            set(project.bim.spatial) | set(project.bim.materials) | set(project.foundation.graph.elements) |
            set(project.foundation.model.sites) | set(project.foundation.model.buildings) |
            set(project.foundation.model.levels))
        unknown_subjects = set(subjects) - known_subjects
        if unknown_subjects:
            raise ValueError(f"unknown unified-project event subjects: {sorted(unknown_subjects)}")
        refs = tuple(evidence_refs)
        known_sources = set(project.foundation.sources) | project.bim.source_refs
        unknown_refs = set(refs) - known_sources
        if unknown_refs:
            raise ValueError(f"unknown unified-project event evidence: {sorted(unknown_refs)}")
        current = self.store.load_snapshot(project.id)
        if current["revision"] != expected_revision:
            from .store import RevisionConflict
            raise RevisionConflict(f"expected revision {expected_revision}, current is {current['revision']}")
        current_content_digest = current["snapshot"].get("content_digest")
        if not isinstance(current_content_digest, str) or len(current_content_digest) != 64:
            raise ValueError("stored unified snapshot has no valid content digest")
        new_digest = project.digest()
        before_payload = {"snapshot_digest": current_content_digest, "details": before}
        after_payload = {"snapshot_digest": new_digest, "details": after}
        return self.store.commit(project_id=project.id, expected_revision=expected_revision,
            event_id=event_id, event_type=event_type, actor_id=actor_id, reason=reason,
            subject_ids=subjects, snapshot=project.snapshot(), before=before_payload,
            after=after_payload, evidence_refs=refs)

    def verify_chain(self, project_id: str) -> bool:
        if not self.store.verify_chain(project_id):
            return False
        stored = self.store.load_snapshot(project_id)
        events = self.store.events(project_id)
        if not events:
            return stored["revision"] == 0
        import json
        previous_after_digest: str | None = None
        for index, event in enumerate(events):
            before_payload = json.loads(event.get("before_json") or "null")
            after_payload = json.loads(event.get("after_json") or "null")
            if not isinstance(before_payload, Mapping) or not isinstance(after_payload, Mapping):
                return False
            before_digest = before_payload.get("snapshot_digest")
            after_digest = after_payload.get("snapshot_digest")
            if not isinstance(before_digest, str) or len(before_digest) != 64:
                return False
            if not isinstance(after_digest, str) or len(after_digest) != 64:
                return False
            if index and before_digest != previous_after_digest:
                return False
            previous_after_digest = after_digest
        snapshot = stored["snapshot"]
        return previous_after_digest == snapshot.get("content_digest")

    def load(self, project_id: str) -> tuple[UnifiedEngineeringProject, int]:
        if not self.verify_chain(project_id):
            raise ValueError("unified project snapshot or event hash chain failed verification")
        stored = self.store.load_snapshot(project_id)
        project = UnifiedEngineeringProject.from_snapshot(stored["snapshot"])
        if project.id != project_id:
            raise ValueError("unified project identity mismatch")
        return project, stored["revision"]

    def events(self, project_id: str) -> list[dict[str, Any]]:
        return self.store.events(project_id)
