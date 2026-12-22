"""Continuum v0.9.6-dev demo: cost + 4D over a model, and the Digital Twin loop.

Run from the repository root:

    python examples/v096_cost_twin_demo.py --output-dir ./artifacts/cost-twin

What it shows:
  * a take-off, BOQ, priced from resources and a market rate, with CSV/XLSX files
  * a CPM schedule on a Sunday-Thursday calendar and a 4D element sequence
  * a Digital Twin store fed by the built-in plant model, which is SIMULATED data

The Digital Twin section prints the simulator warning because no broker or
device is configured here. Point it at a real endpoint with MqttTelemetryConnector,
OpcUaTelemetryConnector or ModbusTelemetryConnector to store live readings.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from continuum_mcp.engineering_platform.core.bim_domain import (
    BIMElement, BIMModel, BIMRelationship, ElementTypeDefinition, MaterialAssignment, MaterialDefinition,
    PropertyDefinition, PropertySetDefinition, SpatialContainer, SpatialKind)
from continuum_mcp.engineering_platform.core.foundation import QuantityValue
from continuum_mcp.engineering_platform.cost import (
    CrewLine, Dependency, ExcavationZone, FourDLink, MarkupPolicy, MarketRate, Productivity, ProjectCalendar,
    RateBook, RebarScheduleEntry, Resource, ResourceLibrary, Supplier, TakeoffOptions, build_boq, build_model_view,
    run_cost_and_4d, run_takeoff)
from continuum_mcp.engineering_platform.twin import (
    AlertEngine, AssetBinder, SeriesSpec, SimulatedPlantConnector, SimulatedPoint, TelemetryPipeline,
    ThresholdRule, TimeSeriesStore)


def build_demo_model() -> BIMModel:
    model = BIMModel("DEMO-COST-TWIN", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    model.register_source("demo-model-export")
    model.add_property_set_definition(PropertySetDefinition("Qto_BaseQuantities", "Base quantities", (
        PropertyDefinition("Length", "quantity", unit="m"),
        PropertyDefinition("Width", "quantity", unit="m"),
        PropertyDefinition("Height", "quantity", unit="m"),
        PropertyDefinition("Depth", "quantity", unit="m"),
        PropertyDefinition("Thickness", "quantity", unit="m"),
        PropertyDefinition("NetArea", "quantity", unit="m2"),
    )))
    model.add_property_set_definition(PropertySetDefinition("Pset_ReinforcingBar", "Reinforcing bar", (
        PropertyDefinition("NominalDiameter", "quantity", unit="mm"),
        PropertyDefinition("BarCount", "integer"),
        PropertyDefinition("BarLength", "quantity", unit="m"),
    )))
    for type_id, name, ifc_class, discipline, psets in (
            ("T-SLAB", "Suspended slab", "IfcSlab", "structural", ("Qto_BaseQuantities",)),
            ("T-BEAM", "Beam", "IfcBeam", "structural", ("Qto_BaseQuantities",)),
            ("T-COL", "Column", "IfcColumn", "structural", ("Qto_BaseQuantities",)),
            ("T-FOOT", "Pad footing", "IfcFooting", "structural", ("Qto_BaseQuantities",)),
            ("T-WALL", "Wall", "IfcWall", "architecture", ("Qto_BaseQuantities",)),
            ("T-OPEN", "Opening", "IfcOpeningElement", "architecture", ("Qto_BaseQuantities",)),
            ("T-REBAR", "Reinforcing bar", "IfcReinforcingBar", "structural", ("Pset_ReinforcingBar",))):
        model.add_type(ElementTypeDefinition(type_id, name, ifc_class, discipline, property_set_ids=psets))
    model.add_spatial_container(SpatialContainer("SITE", "Site", SpatialKind.SITE))
    model.add_spatial_container(SpatialContainer("BLDG", "Building", SpatialKind.BUILDING, "SITE"))
    model.add_spatial_container(SpatialContainer(
        "L1", "Level 1", SpatialKind.STOREY, "BLDG",
        elevation=QuantityValue(0, "m", model.unit_registry)))
    for material_id, name, category in (("M-C30", "C30/37 Concrete", "concrete"),
                                        ("M-BLK", "200mm blockwork", "masonry"),
                                        ("M-STEEL", "B420D reinforcement", "steel")):
        model.add_material(MaterialDefinition(material_id, name, category, {}, source_refs=("demo-model-export",)))

    def add(element_id, type_id, name, props, pset="Qto_BaseQuantities", materials=()):
        model.add_element(BIMElement(element_id, type_id, name, "L1", {pset: props},
                                     source_refs=("demo-model-export",)))
        for material_id in materials:
            model.assign_material(MaterialAssignment(element_id, material_id, "primary"))

    add("SLAB-1", "T-SLAB", "Roof slab", {"Length": QuantityValue(6, "m", model.unit_registry),
                                          "Width": QuantityValue(4, "m", model.unit_registry),
                                          "Thickness": QuantityValue(0.2, "m", model.unit_registry),
                                          "NetArea": QuantityValue(24, "m2", model.unit_registry)}, materials=("M-C30",))
    add("BEAM-1", "T-BEAM", "Beam B1", {"Length": QuantityValue(6, "m", model.unit_registry),
                                        "Width": QuantityValue(0.3, "m", model.unit_registry),
                                        "Depth": QuantityValue(0.6, "m", model.unit_registry)}, materials=("M-C30",))
    add("COL-1", "T-COL", "Column C1", {"Width": QuantityValue(0.4, "m", model.unit_registry),
                                        "Depth": QuantityValue(0.4, "m", model.unit_registry),
                                        "Height": QuantityValue(3, "m", model.unit_registry)}, materials=("M-C30",))
    add("FOOT-1", "T-FOOT", "Footing F1", {"Length": QuantityValue(2, "m", model.unit_registry),
                                           "Width": QuantityValue(2, "m", model.unit_registry),
                                           "Depth": QuantityValue(0.5, "m", model.unit_registry)}, materials=("M-C30",))
    add("WALL-1", "T-WALL", "Concrete wall", {"Length": QuantityValue(5, "m", model.unit_registry),
                                              "Height": QuantityValue(3, "m", model.unit_registry),
                                              "Thickness": QuantityValue(0.2, "m", model.unit_registry)},
        materials=("M-C30",))
    add("WALL-2", "T-WALL", "Block wall", {"Length": QuantityValue(4, "m", model.unit_registry),
                                           "Height": QuantityValue(3, "m", model.unit_registry),
                                           "Thickness": QuantityValue(0.2, "m", model.unit_registry)},
        materials=("M-BLK",))
    add("OPEN-1", "T-OPEN", "Door opening", {"Width": QuantityValue(1, "m", model.unit_registry),
                                             "Height": QuantityValue(2.1, "m", model.unit_registry)})
    add("RB-1", "T-REBAR", "Beam main bars", {"NominalDiameter": QuantityValue(16, "mm", model.unit_registry),
                                              "BarCount": 6, "BarLength": QuantityValue(5.6, "m", model.unit_registry)},
        pset="Pset_ReinforcingBar", materials=("M-STEEL",))
    model.add_relationship(BIMRelationship("WALL-1", "hosts", "OPEN-1"))
    return model


def build_library() -> ResourceLibrary:
    library = ResourceLibrary()
    library.add_supplier(Supplier("SUP-1", "Ready-mix and materials supplier", "مورد خرسانة ومواد",
                                  source_ref="quote-2026-12-01"))
    library.add_supplier(Supplier("SUP-2", "Steel supplier", "مورد حديد", source_ref="quote-2026-12-05"))
    library.add_resource(Resource("R-CONC", "material", "C30 ready-mix concrete", "m3", 1450, "EGP",
                                  "quote-2026-12-01", date(2026, 11, 1), supplier_id="SUP-1"))
    library.add_resource(Resource("R-PUMP", "equipment", "Concrete pump", "hr", 350, "EGP",
                                  "plant-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-CONC-CREW", "labour", "Concrete gang", "hr", 60, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-CARP", "labour", "Carpenter", "hr", 55, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-PLY", "material", "Plywood formwork panel", "m2", 90, "EGP",
                                  "quote-2026-12-01", date(2026, 11, 1), supplier_id="SUP-1"))
    library.add_resource(Resource("R-TIMBER", "material", "Timber batten", "m3", 4500, "EGP",
                                  "quote-2026-12-01", date(2026, 11, 1), supplier_id="SUP-1"))
    library.add_resource(Resource("R-STEEL", "material", "B420D bar", "kg", 38, "EGP",
                                  "quote-2026-12-05", date(2026, 11, 1), supplier_id="SUP-2"))
    library.add_resource(Resource("R-FIXER", "labour", "Steel fixer", "hr", 45, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-BLOCK", "material", "200mm block", "m2", 120, "EGP",
                                  "quote-2026-12-01", date(2026, 11, 1), supplier_id="SUP-1"))
    library.add_resource(Resource("R-MASON", "labour", "Mason", "hr", 50, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-EXC", "equipment", "Excavator", "hr", 400, "EGP",
                                  "plant-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-GANG", "labour", "General gang", "hr", 50, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_productivity(Productivity("concrete", "category", "m3", 8.0,
                                          crew=(CrewLine("R-CONC-CREW", 4),), equipment=(CrewLine("R-PUMP", 1),),
                                          material_consumption={"R-CONC": 1.02}))
    library.add_productivity(Productivity("formwork", "category", "m2", 8.0,
                                          crew=(CrewLine("R-CARP", 3),),
                                          material_consumption={"R-PLY": 0.15, "R-TIMBER": 0.01}))
    library.add_productivity(Productivity("reinforcement", "category", "kg", 500.0,
                                          crew=(CrewLine("R-FIXER", 2),), material_consumption={"R-STEEL": 1.05}))
    library.add_productivity(Productivity("masonry", "category", "m2", 6.0,
                                          crew=(CrewLine("R-MASON", 2),), material_consumption={"R-BLOCK": 1.05}))
    library.add_productivity(Productivity("earthworks", "category", "m3", 40.0,
                                          crew=(CrewLine("R-GANG", 2),), equipment=(CrewLine("R-EXC", 1),)))
    library.add_productivity(Productivity("openings", "category", "nr", 4.0, crew=(CrewLine("R-MASON", 2),)))
    return library


def run_cost(model, library, output_dir: Path) -> dict:
    zones = (ExcavationZone("PIT-F1", 2, 2, 1.2, working_space_m=0.3, side_slope_hv=0.5,
                            bedding_thickness_m=0.1, concrete_element_ids=("FOOT-1",),
                            soil_type="sandy", source_ref="soil-report-01"),)
    rebar = {"BEAM-1": (RebarScheduleEntry("BEAM-1", 12, 20, 6.0, mark="B1-01", grade="B420D",
                                          source_ref="bar-bending-schedule-01"),)}
    dependencies = {
        "EXCAV|sandy": (),
        "BACKFILL|granular": (Dependency("EXCAV|sandy"),),
        "DISPOSAL|surplus": (Dependency("EXCAV|sandy"),),
        "CONC|footing|C30": (Dependency("EXCAV|sandy"),),
        "CONC|column|C30": (Dependency("CONC|footing|C30"),),
        "CONC|beam|C30": (Dependency("CONC|column|C30"),),
        "CONC|slab|C30": (Dependency("CONC|beam|C30"),),
        "CONC|wall|C30": (Dependency("CONC|slab|C30"),),
    }
    takeoff = run_takeoff(build_model_view(model), excavation_zones=zones, rebar_schedules=rebar,
                          options=TakeoffOptions(beam_top_deduction_m=0.12))
    boq = build_boq(takeoff, library=library,
                    rate_book=RateBook((MarketRate("FORM|beam", "m2", 95.0, "EGP", "market-rate-survey-2026-12",
                                                   date(2026, 12, 1)),)),
                    as_of=date(2026, 12, 20), currency="EGP", markup=MarkupPolicy(0.08, 0.05, 0.03),
                    project_name="Demo building")
    # Only building elements are sequenced. Reinforcement bars and openings are
    # part of their host element, not separate installations.
    view = build_model_view(model)
    not_sequenced = {element.element_id for element in view.elements.values()
                     if element.ifc_class in ("IfcReinforcingBar", "IfcOpeningElement")}
    links = tuple(FourDLink(f"ACT-{item.code.replace('.', '')}",
                            tuple(element_id for element_id in item.element_ids
                                  if element_id not in not_sequenced))
                  for item in boq.items if item.category in ("concrete", "masonry", "insulation"))
    report = run_cost_and_4d(model=model, library=library, rate_book=RateBook(), currency="EGP",
                             as_of=date(2026, 12, 20), project_start=date(2027, 1, 3),
                             calendar=ProjectCalendar("egypt-sun-thu", (6, 0, 1, 2, 3)),
                             excavation_zones=zones, rebar_schedules=rebar,
                             takeoff_options=TakeoffOptions(beam_top_deduction_m=0.12),
                             markup=MarkupPolicy(0.08, 0.05, 0.03), project_name="Demo building",
                             dependencies=dependencies, fourd_links=links,
                             fourd_scope=[element_id for element_id in view.elements
                                          if element_id not in not_sequenced],
                             output_dir=output_dir)
    return report.summary()


def run_twin(output_dir: Path) -> dict:
    store = TimeSeriesStore(output_dir / "twin.db")
    connector = SimulatedPlantConnector([
        SimulatedPoint("pump1.pressure", "bar", 4.5, 0.0, 10.0, 0.4),
        SimulatedPoint("pump1.temperature", "degC", 60.0, 0.0, 120.0, 1.5),
    ], seed=20261222)
    binder = AssetBinder.for_model(store, {"PMP-1"})
    specs = {"pump1.pressure": SeriesSpec("plant.pump1.pressure", "pressure", "bar", "PMP-1"),
             "pump1.temperature": SeriesSpec("plant.pump1.temperature", "temperature", "degC", "PMP-1")}
    engine = AlertEngine(store, [
        ThresholdRule("PRESSURE-HIGH", "plant.pump1.pressure", "above", 9.5, hysteresis=0.2, severity="warning"),
        ThresholdRule("TEMP-HIGH", "plant.pump1.temperature", "above", 100.0, for_seconds=0.0, severity="critical"),
    ])
    pipeline = TelemetryPipeline(store, connector, specs, alert_engine=engine)
    info = pipeline.connect()
    reports = pipeline.run(iterations=20, interval_seconds=0.01)
    binder.bind("plant.pump1.pressure", "PMP-1")
    return {
        "connection": info.as_dict(),
        "simulator_warning": connector.describe()["warning"],
        "reports": len(reports),
        "samples_stored": store.count(),
        "alerts": [event.as_dict() for report in reports for event in report.alerts],
        "binding": binder.coverage(),
        "latest": {series.series_id: (store.latest(series.series_id).value
                                      if store.latest(series.series_id) else None)
                   for series in store.list_series()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="artifacts/cost-twin")
    arguments = parser.parse_args()
    output_dir = Path(arguments.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    model = build_demo_model()
    library = build_library()
    cost_summary = run_cost(model, library, output_dir)
    twin_summary = run_twin(output_dir)

    print("COST + 4D")
    print(json.dumps({"boq": cost_summary["boq"], "schedule": cost_summary["schedule"],
                      "four_d": cost_summary["four_d"]}, indent=2, ensure_ascii=False))
    print("\nDIGITAL TWIN")
    print(f"  {twin_summary['simulator_warning']}")
    print(json.dumps({"samples_stored": twin_summary["samples_stored"], "alerts": twin_summary["alerts"],
                      "binding": twin_summary["binding"], "latest": twin_summary["latest"]},
                     indent=2, ensure_ascii=False))
    print("\nFILES")
    for path in sorted(output_dir.iterdir()):
        print(f"  {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
