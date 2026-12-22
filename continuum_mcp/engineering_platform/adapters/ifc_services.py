"""Native IFC service layer over optional IfcOpenShell/IfcTester.

Schema validation and IDS execution are delegated to the official CLIs. The
BCF check here validates ZIP/package integrity and referenced viewpoint files;
it is not an XSD conformance certification. COBie extraction preserves missing
fields as blank and reports them rather than fabricating operational data.
"""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import csv
import math
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from typing import Any


class IfcNativeServices:
    def __init__(self):
        try:
            import ifcopenshell
            import ifcopenshell.util.element
        except ImportError as exc:
            raise RuntimeError("IFC native services require optional dependency: ifcopenshell") from exc
        self.ifcopenshell = ifcopenshell
        self.element_util = ifcopenshell.util.element

    def open(self, path: str | Path, *, required_schema: str | None = None):
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        model = self.ifcopenshell.open(str(path))
        schema = str(getattr(model, "schema", "") or "")
        if required_schema and schema.upper() != required_schema.upper():
            raise ValueError(f"schema mismatch: required {required_schema}, received {schema}")
        return model

    def validate_schema(self, path: str | Path, *, express_rules: bool = True, timeout_seconds: int = 180):
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        command = [sys.executable, "-m", "ifcopenshell.validate", str(path)]
        if express_rules:
            command.append("--rules")
        command.extend(["--json", "--fields"])
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds, check=False)
        except FileNotFoundError as exc:
            raise RuntimeError("IfcOpenShell validator module is unavailable") from exc
        except subprocess.TimeoutExpired:
            return {"passed": False, "status": "timeout", "timeout_seconds": timeout_seconds,
                    "command": command, "stdout": "", "stderr": "validator timed out"}
        return {"passed": completed.returncode == 0, "status": "passed" if completed.returncode == 0 else "failed",
                "return_code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr,
                "command": command}

    def validate_ids(self, ifc_path: str | Path, ids_path: str | Path, *, report_path: str | Path | None = None,
                     timeout_seconds: int = 180):
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        ifc_path, ids_path = Path(ifc_path), Path(ids_path)
        if not ifc_path.is_file() or not ids_path.is_file():
            raise FileNotFoundError(ifc_path if not ifc_path.is_file() else ids_path)
        command = [sys.executable, "-m", "ifctester", str(ids_path), str(ifc_path)]
        if report_path:
            report_path = Path(report_path)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            command.extend(["-r", "Html", "-o", str(report_path)])
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds, check=False)
        except subprocess.TimeoutExpired:
            return {"passed": False, "status": "timeout", "timeout_seconds": timeout_seconds,
                    "report_path": str(report_path) if report_path else None}
        return {"passed": completed.returncode == 0, "status": "passed" if completed.returncode == 0 else "failed",
                "return_code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr,
                "report_path": str(report_path) if report_path else None,
                "report_created": bool(report_path and report_path.is_file())}

    def export_cobie_component_extract(self, model, output_csv: str | Path):
        """Export a cautious COBie Component-oriented extract, not a certified COBie deliverable."""
        output_csv = Path(output_csv)
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        fields = ["Name", "CreatedBy", "CreatedOn", "TypeName", "SpaceNames", "Description",
                  "SerialNumber", "InstallationDate", "WarrantyStartDate", "Tag", "AssetIdentifier",
                  "SpatialContainerNames",
                  "ExternalEntity", "ExternalID", "ExternalSystem"]
        rows, missing = [], {}
        for element in model.by_type("IfcElement"):
            gid = getattr(element, "GlobalId", None)
            if not gid:
                continue
            psets = self.element_util.get_psets(element, should_inherit=True)
            props = {}
            for pset_name, values in psets.items():
                if isinstance(values, dict):
                    for key, value in values.items():
                        props[f"{pset_name}.{key}"] = value
                        props.setdefault(key, value)
            contained, spaces = [], []
            for rel in getattr(element, "ContainedInStructure", ()) or ():
                spatial = getattr(rel, "RelatingStructure", None)
                if spatial is not None and getattr(spatial, "Name", None):
                    contained.append(str(spatial.Name))
                    if getattr(spatial, "is_a", lambda: "")() == "IfcSpace":
                        spaces.append(str(spatial.Name))
            row = {
                "Name": getattr(element, "Name", None), "CreatedBy": None, "CreatedOn": None,
                "TypeName": getattr(getattr(element, "IsTypedBy", [None])[0], "RelatingType", None).Name
                    if getattr(element, "IsTypedBy", None) and getattr(element.IsTypedBy[0], "RelatingType", None) else None,
                "SpaceNames": "; ".join(sorted(set(spaces))) or None,
                "SpatialContainerNames": "; ".join(sorted(set(contained))) or None,
                "Description": getattr(element, "Description", None),
                "SerialNumber": props.get("SerialNumber"), "InstallationDate": props.get("InstallationDate"),
                "WarrantyStartDate": props.get("WarrantyStartDate"), "Tag": getattr(element, "Tag", None),
                "AssetIdentifier": gid, "ExternalEntity": element.is_a(), "ExternalID": gid,
                "ExternalSystem": "IFC GlobalId / IfcOpenShell extract",
            }
            for key in fields:
                if row.get(key) in (None, ""):
                    missing[key] = missing.get(key, 0) + 1
            rows.append(row)
        with output_csv.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return {"path": str(output_csv), "components": len(rows), "columns": fields,
                "missing_values_by_column": missing, "cobie_conformance": "not_claimed",
                "note": "This is a source-preserving Component extract; COBie workbook/schema validation and required field completion remain separate gates."}


def validate_bcf_package(path: str | Path, *, max_members: int = 10000,
                          max_total_uncompressed_bytes: int = 512 * 1024 * 1024,
                          max_compression_ratio: float = 200.0) -> dict[str, Any]:
    """Validate BCF archive integrity and minimum topic/viewpoint references.

    This deliberately does not claim full BCF XSD/semantic validation. Archive
    member, uncompressed-size, and compression-ratio limits reduce ZIP-bomb risk.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    errors, warnings, topics = [], [], []
    if (max_members <= 0 or max_total_uncompressed_bytes <= 0 or
            not math.isfinite(float(max_compression_ratio)) or max_compression_ratio < 1):
        raise ValueError("BCF archive limits must be positive and compression ratio at least 1")
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            total_uncompressed = sum(info.file_size for info in infos)
            unsafe_size = len(infos) > max_members or total_uncompressed > max_total_uncompressed_bytes
            if len(infos) > max_members:
                errors.append(f"archive member count exceeds limit: {len(infos)} > {max_members}")
            if total_uncompressed > max_total_uncompressed_bytes:
                errors.append(f"archive uncompressed size exceeds limit: {total_uncompressed} > {max_total_uncompressed_bytes}")
            for info in infos:
                ratio = info.file_size / max(1, info.compress_size)
                if ratio > max_compression_ratio:
                    errors.append(f"archive compression ratio exceeds limit for: {info.filename}")
            if unsafe_size or any("compression ratio exceeds limit" in error for error in errors):
                return {"passed": False, "status": "resource_limit_exceeded", "errors": errors,
                        "warnings": warnings, "validation_scope": "archive resource limits checked; content not decompressed"}
            if len(names) != len(set(names)):
                errors.append("duplicate ZIP member names")
            for name in names:
                normalized = name.replace("\\", "/")
                member = PurePosixPath(normalized)
                has_drive = len(normalized) >= 2 and normalized[1] == ":"
                if member.is_absolute() or has_drive or ".." in member.parts:
                    errors.append(f"unsafe archive path: {name}")
            bad = archive.testzip()
            if bad:
                errors.append(f"corrupt ZIP member: {bad}")
            if "bcf.version" not in names:
                errors.append("missing bcf.version")
            else:
                try:
                    if archive.getinfo("bcf.version").file_size > 1024 * 1024:
                        raise ValueError("bcf.version exceeds 1 MiB")
                    root = ET.fromstring(archive.read("bcf.version"))
                    version = root.attrib.get("VersionId") or root.attrib.get("Version")
                    if version not in {"2.1", "3.0"}:
                        errors.append(f"unsupported or missing BCF version: {version}")
                except (ET.ParseError, ValueError) as exc:
                    errors.append(f"bcf.version is invalid: {exc}")
                    version = None
            dirs = sorted({name.split("/", 1)[0] for name in names if "/" in name and name.split("/", 1)[0]})
            for folder in dirs:
                markup_name = f"{folder}/markup.bcf"
                if markup_name not in names:
                    continue
                try:
                    if archive.getinfo(markup_name).file_size > 10 * 1024 * 1024:
                        raise ValueError(f"{markup_name} exceeds 10 MiB")
                    markup = ET.fromstring(archive.read(markup_name))
                    referenced = []
                    for node in markup.iter():
                        if node.tag.rsplit("}", 1)[-1] in {"ViewPoint", "Snapshot"} and node.text:
                            referenced.append(f"{folder}/{node.text.strip()}")
                    missing = [ref for ref in referenced if ref not in names]
                    if missing:
                        errors.extend([f"missing BCF topic reference: {ref}" for ref in missing])
                    topics.append({"folder": folder, "markup_valid_xml": True,
                                   "viewpoint_references": len(referenced), "missing_references": missing})
                except ET.ParseError:
                    errors.append(f"invalid markup.bcf XML in {folder}")
                except ValueError as exc:
                    errors.append(str(exc))
            if not topics:
                warnings.append("no topic markup.bcf files found")
    except zipfile.BadZipFile:
        return {"passed": False, "status": "invalid_zip", "errors": ["not a valid ZIP archive"], "warnings": []}
    return {"passed": not errors, "status": "package_integrity_passed" if not errors else "review_required",
            "version": locals().get("version"), "topic_count": len(topics), "topics": topics,
            "errors": errors, "warnings": warnings,
            "validation_scope": "ZIP integrity, version XML, markup XML, and referenced viewpoint/snapshot presence; not full BCF XSD conformance"}


def probe_ifc_services() -> dict[str, Any]:
    try:
        import ifcopenshell
        ifc = True
        version = getattr(ifcopenshell, "version", "unknown")
    except ImportError:
        ifc, version = False, None
    try:
        import ifctester  # noqa: F401
        ids = True
    except ImportError:
        ids = False
    return {"ifcopenshell_available": ifc, "ifcopenshell_version": version,
            "ifctester_available": ids, "schema_validation_available": ifc,
            "ids_validation_available": ids}
