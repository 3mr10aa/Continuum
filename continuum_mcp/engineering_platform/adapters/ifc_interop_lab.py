"""Evidence-oriented IFC/IDS/COBie interoperability laboratory.

IfcOpenShell and IfcTester are optional native dependencies. The lab keeps
semantic inspection, EXPRESS/schema validation, IDS execution, round-trip
comparison, and project-defined COBie workbook contracts as separate gates.
It does not issue IFC/COBie certification.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping


class IfcInteropLab:
    def __init__(self, *, ifc_adapter=None, services=None):
        self._adapter = ifc_adapter
        self._services = services

    def dependency_status(self) -> dict[str, dict[str, Any]]:
        status = {}
        for module in ("ifcopenshell", "ifctester", "openpyxl"):
            try:
                imported = __import__(module)
                status[module] = {"available":True,"version":str(getattr(imported,"__version__","unknown"))}
            except ImportError:
                status[module] = {"available":False,"version":None}
        return status

    def _native(self):
        if self._adapter is None:
            from .ifc import IfcOpenShellAdapter
            self._adapter = IfcOpenShellAdapter()
        if self._services is None:
            from .ifc_services import IfcNativeServices
            self._services = IfcNativeServices()
        return self._adapter, self._services

    def inspect_ifc(self, path: str | Path, *, require_ifc43: bool = True) -> dict[str, Any]:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        adapter, services = self._native()
        model = services.open(path, required_schema="IFC4X3_ADD2" if require_ifc43 else None)
        snapshots = adapter.snapshot(model)
        classes: dict[str,int] = {}
        for item in snapshots:
            classes[item.ifc_class] = classes.get(item.ifc_class,0)+1
        return {"path":str(path.resolve()),"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                "schema":str(getattr(model,"schema","unknown")),"product_count":len(snapshots),
                "classes":dict(sorted(classes.items())),
                "global_ids":tuple(item.global_id for item in snapshots),
                "snapshot_digest":hashlib.sha256(json.dumps(
                    [item.__dict__ for item in snapshots],sort_keys=True,default=str,
                    separators=(",",":")).encode()).hexdigest(),
                "semantic_inspection":"passed","geometry_digest_complete":all(
                    item.representation_digest is not None for item in snapshots)}

    def validate_ifc(self, path: str | Path, *, ids_path: str | Path | None = None,
                     schema_timeout_seconds: int = 180, ids_timeout_seconds: int = 180) -> dict[str, Any]:
        adapter, services = self._native()
        inspection = self.inspect_ifc(path,require_ifc43=True)
        schema = services.validate_schema(path,express_rules=True,timeout_seconds=schema_timeout_seconds)
        ids = None
        if ids_path is not None:
            ids = services.validate_ids(path,ids_path,timeout_seconds=ids_timeout_seconds)
        passed = bool(inspection["semantic_inspection"] == "passed" and schema.get("passed") and
                      (ids is None or ids.get("passed")))
        return {"passed":passed,"inspection":inspection,"schema_validation":schema,
                "ids_validation":ids,"certification":"not_claimed",
                "gate":"IFC4.3 schema/EXPRESS and requested IDS execution; geometry completeness reported separately"}

    def round_trip(self, model, output_path: str | Path, *, numeric_tolerance: float = 1e-9):
        adapter, _ = self._native()
        return adapter.write_and_audit_round_trip(model,output_path,numeric_tolerance=numeric_tolerance)

    @staticmethod
    def validate_cobie_workbook(path: str | Path, contract: Mapping[str, Any]) -> dict[str, Any]:
        """Validate a workbook against an explicit project contract.

        Contract shape:
        {"sheets": {"Component": {"required_columns": [...],
          "required_nonempty": [...], "allowed_values": {"Status": [...]}}}}
        This is deliberately not represented as universal COBie compliance.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        if not isinstance(contract, Mapping) or not isinstance(contract.get("sheets"),Mapping) or not contract["sheets"]:
            raise ValueError("a non-empty project contract with a 'sheets' mapping is required")
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("COBie workbook validation requires optional dependency openpyxl") from exc
        workbook = load_workbook(path,read_only=True,data_only=True)
        errors, warnings, report = [], [], {}
        try:
            for sheet_name, rules in contract["sheets"].items():
                if sheet_name not in workbook.sheetnames:
                    errors.append(f"missing required sheet: {sheet_name}")
                    report[sheet_name] = {"present":False}
                    continue
                if not isinstance(rules,Mapping):
                    raise ValueError(f"contract rules for sheet {sheet_name!r} must be a mapping")
                sheet = workbook[sheet_name]
                rows = sheet.iter_rows(values_only=True)
                header_row = next(rows,None)
                headers = [str(v).strip() if v is not None else "" for v in (header_row or ())]
                if len(headers) != len(set(h for h in headers if h)):
                    errors.append(f"{sheet_name}: duplicate non-empty column headers")
                header_index = {name:i for i,name in enumerate(headers) if name}
                required_columns = list(rules.get("required_columns",()))
                missing_columns = [column for column in required_columns if column not in header_index]
                if missing_columns:
                    errors.append(f"{sheet_name}: missing required columns: {missing_columns}")
                row_count = 0
                nonempty_counts = {column:0 for column in rules.get("required_nonempty",())}
                invalid_values = {column:[] for column in rules.get("allowed_values",{})}
                for row_number, row in enumerate(rows,start=2):
                    if not any(value is not None and str(value).strip() for value in row):
                        continue
                    row_count += 1
                    for column in nonempty_counts:
                        if column in header_index and header_index[column] < len(row):
                            value = row[header_index[column]]
                            if value is not None and str(value).strip():
                                nonempty_counts[column] += 1
                    for column, allowed in rules.get("allowed_values",{}).items():
                        if column in header_index and header_index[column] < len(row):
                            value = row[header_index[column]]
                            if value is not None and str(value).strip() and value not in allowed:
                                invalid_values[column].append({"row":row_number,"value":str(value)})
                for column, count in nonempty_counts.items():
                    if column not in header_index:
                        continue
                    if count != row_count:
                        errors.append(f"{sheet_name}: {column} is blank in {row_count-count} of {row_count} populated rows")
                for column, bad in invalid_values.items():
                    if bad:
                        errors.append(f"{sheet_name}: {column} contains values outside the contract")
                report[sheet_name] = {"present":True,"headers":headers,"row_count":row_count,
                                      "missing_columns":missing_columns,"required_nonempty_counts":nonempty_counts,
                                      "invalid_values":invalid_values}
        finally:
            workbook.close()
        return {"passed":not errors,"status":"contract_passed" if not errors else "contract_failed",
                "workbook":str(path.resolve()),"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                "sheets":report,"errors":errors,"warnings":warnings,
                "conformance":"project-defined-contract-only; formal COBie certification not claimed"}


def probe_ifc_interop_lab() -> dict[str, Any]:
    lab = IfcInteropLab()
    deps = lab.dependency_status()
    return {"available":deps["ifcopenshell"]["available"],"dependencies":deps,
            "capabilities":{"native_ifc_read":deps["ifcopenshell"]["available"],
                            "ids_cli":deps["ifctester"]["available"],
                            "cobie_xlsx_contract":deps["openpyxl"]["available"]},
            "certification":"not_claimed"}
