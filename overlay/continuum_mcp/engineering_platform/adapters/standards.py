"""Standards capability registry. `implemented` means verified interoperability,
not merely that an adapter skeleton or optional API binding exists.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class StandardCapability:
    name: str
    role: str
    implemented: bool
    scope: str
    limitations: str


CAPABILITIES = (
    StandardCapability(
        "IFC 4.3", "openBIM exchange", False,
        "Optional IfcOpenShell reader, IFC4X3 schema gate, normalized product snapshots, schema validator hook, and semantic write/read audit are coded.",
        "Not full IFC authoring; representation geometry digest is not compared; optional IfcOpenShell was not installed in the v0.4.0 test environment; no golden-file round-trip certification.",
    ),
    StandardCapability(
        "IFC 4.0/4.3 IDS", "information requirements", False,
        "Optional IfcTester CLI bridge delegates IDS validation and JSON reporting to the upstream validator.",
        "IfcTester was not installed or executed against official positive/negative IDS fixtures in this environment.",
    ),
    StandardCapability(
        "BCF 3.0", "issue exchange", False,
        "Optional BCF-XML adapter for basic topic package creation and reading.",
        "bcf-client was not installed; viewpoints, component selections, camera and snapshot exchange are not implemented or tested.",
    ),
    StandardCapability(
        "COBie", "asset handover", False,
        "Optional IfcFM bridge for COBie 2.4/3 workbook extraction from IFC.",
        "IfcFM was not installed; field mapping and semantic completeness are not validated.",
    ),
    StandardCapability("gbXML", "building energy exchange", False,
                       "Future thermal zone and system exchange.", "No gbXML schema adapter or validation tests."),
    StandardCapability("CityGML 3.0", "city model exchange", False,
                       "Future geospatial/BIM bridge.", "No ADE or LoD conformance tests."),
    StandardCapability("LandXML", "civil exchange", False,
                       "Future alignment/surface exchange.", "No LandXML parser or round-trip tests."),
    StandardCapability("DXF", "2D CAD exchange", True,
                       "Optional ezdxf adapter for common DXF entities with source handles, layers and file units retained.",
                       "Does not read DWG and does not infer BIM semantics from layer names; some entity variants and nested transforms still require validation."),
    StandardCapability("glTF 2.0 / GLB", "3D visualization exchange", True,
                       "Existing mesh export path.", "Visualization format, not authoritative BIM or a replacement for IFC semantics."),
)


def capability_report():
    """Return an honest capability inventory; false is not the same as absent code."""
    return [capability.__dict__.copy() for capability in CAPABILITIES]
