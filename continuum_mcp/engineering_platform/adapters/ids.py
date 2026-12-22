"""Official IDS checking through the optional IfcTester command-line interface."""
from __future__ import annotations
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def validate_ids_file(ids_path, ifc_path, *, output_path=None):
    """Validate an IFC file against a buildingSMART IDS using IfcTester.

    The .ids schema audit and IFC applicability/requirements checks are delegated
    to IfcTester. A missing dependency or absent report is an explicit error.
    """
    ids_file=Path(ids_path); ifc_file=Path(ifc_path)
    if not ids_file.is_file(): raise FileNotFoundError(ids_file)
    if not ifc_file.is_file(): raise FileNotFoundError(ifc_file)
    temporary=None
    if output_path is None:
        temporary=tempfile.TemporaryDirectory(prefix="continuum-ids-")
        report_path=Path(temporary.name)/"ids-report.json"
    else:
        report_path=Path(output_path)
        report_path.parent.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,"-m","ifctester",str(ids_file),str(ifc_file),"-r","Json","-o",str(report_path)]
    try:
        completed=subprocess.run(command,capture_output=True,text=True,check=False)
        if not report_path.is_file():
            raise RuntimeError("IfcTester did not produce a JSON report; check its installation and CLI output. " + completed.stderr[-2000:])
        report=json.loads(report_path.read_text(encoding="utf-8"))
        return {"passed":completed.returncode==0,"return_code":completed.returncode,
                "report":report,"stdout":completed.stdout,"stderr":completed.stderr,
                "ids_file":str(ids_file),"ifc_file":str(ifc_file),
                "standard":"buildingSMART IDS 1.0"}
    finally:
        if temporary is not None: temporary.cleanup()
