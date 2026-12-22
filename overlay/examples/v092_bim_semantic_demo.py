"""Build and validate a small architecture + MEP semantic BIM model."""
from continuum_mcp.engineering_platform import (
    BIMModel, BIMElement, ElementTypeDefinition, PropertyDefinition,
    PropertySetDefinition, SpatialContainer, SpatialKind, MaterialDefinition,
    MaterialAssignment, Port, PortDomain, PortDirection, PortConnection,
    SystemDefinition,
)
from continuum_mcp.engineering_platform.core.foundation import QuantityValue


def main():
    model = BIMModel("DEMO-CONTINUUM", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    model.register_source("demo-survey")
    model.register_reference_frame("site-local")
    model.register_geometry("wall-geometry-01")

    model.add_property_set_definition(PropertySetDefinition("Pset_WallCommon", "Wall Common", (
        PropertyDefinition("FireRating", "text", required=True),
        PropertyDefinition("LoadBearing", "boolean", required=True),
        PropertyDefinition("Thickness", "quantity", required=True, unit="mm", minimum=0.001),
    )))
    model.add_type(ElementTypeDefinition("TYPE-WALL", "Concrete Wall", "IfcWall", "architecture",
        property_set_ids=("Pset_WallCommon",), allowed_material_categories=("concrete",)))
    model.add_type(ElementTypeDefinition("TYPE-PUMP", "Hydronic Pump", "IfcPump", "mechanical"))
    model.add_type(ElementTypeDefinition("TYPE-PIPE", "Hydronic Pipe", "IfcPipeSegment", "mechanical"))

    model.add_spatial_container(SpatialContainer("SITE", "Demonstration Site", SpatialKind.SITE))
    model.add_spatial_container(SpatialContainer("BUILDING", "Building A", SpatialKind.BUILDING, "SITE"))
    model.add_spatial_container(SpatialContainer("GROUND", "Ground Floor", SpatialKind.STOREY, "BUILDING",
        elevation=QuantityValue(0, "m", model.unit_registry)))
    model.add_spatial_container(SpatialContainer("PLANT", "Plant Room", SpatialKind.SPACE, "GROUND"))

    model.add_material(MaterialDefinition("CONCRETE-C30", "C30 Concrete", "concrete",
        {"compressive_strength": QuantityValue(30, "MPa", model.unit_registry)}, ("demo-survey",)))
    model.add_element(BIMElement("WALL-01", "TYPE-WALL", "Plant Room Wall", "PLANT",
        {"Pset_WallCommon": {"FireRating": "120 min", "LoadBearing": True,
         "Thickness": QuantityValue(200, "mm", model.unit_registry)}},
        source_refs=("demo-survey",), geometry_ref="wall-geometry-01", external_ids={"demo": "wall-001"}))
    model.assign_material(MaterialAssignment("WALL-01", "CONCRETE-C30", "primary"))

    model.add_element(BIMElement("PUMP-01", "TYPE-PUMP", "Heating Pump", "PLANT"))
    model.add_element(BIMElement("PIPE-01", "TYPE-PIPE", "Pump Discharge Pipe", "PLANT"))
    model.add_port(Port("PUMP-OUT", "PUMP-01", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_port(Port("PIPE-IN", "PIPE-01", PortDomain.HYDRONIC, PortDirection.IN, "DN50"))
    model.connect_ports(PortConnection("CONN-01", "PUMP-OUT", "PIPE-IN"))
    model.add_system(SystemDefinition("SYS-CHW", "Hydronic Distribution", PortDomain.HYDRONIC,
        element_ids=("PUMP-01", "PIPE-01"), port_ids=("PUMP-OUT", "PIPE-IN")))

    report = model.validate()
    print({"valid": report["valid"], "counts": report["counts"], "digest": model.digest(), "errors": report["errors"]})
    if not report["valid"]:
        raise SystemExit(1)
    snapshot = model.canonical_dict()
    restored = BIMModel.from_canonical_dict(snapshot)
    if restored.digest() != model.digest():
        raise SystemExit("BIM snapshot digest mismatch after rehydration")
    print("BIM semantic model snapshot/rehydration: PASS")


if __name__ == "__main__":
    main()
