"""Fixtures for the cost / 4D / digital twin tests.

The demo model is a small but complete structural model built through the real
``BIMModel`` API so the tests exercise the same path the platform uses.
"""
from __future__ import annotations

from datetime import date

import pytest

from continuum_mcp.engineering_platform.core.bim_domain import (
    BIMElement, BIMModel, BIMRelationship, ElementTypeDefinition, MaterialAssignment, MaterialDefinition,
    PropertyDefinition, PropertySetDefinition, SpatialContainer, SpatialKind)
from continuum_mcp.engineering_platform.core.foundation import QuantityValue
from continuum_mcp.engineering_platform.cost import (
    CrewLine, Dependency, ExcavationZone, MarkupPolicy, MarketRate, Productivity, ProjectCalendar, RateBook,
    RebarScheduleEntry, Resource, ResourceLibrary, Supplier, TakeoffOptions)


def _q(model, value, unit):
    return QuantityValue(value, unit, model.unit_registry)


def build_demo_model():
    model = BIMModel("PRJ-001", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    model.register_source("model-export-001")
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
    types = (
        ("T-SLAB", "Suspended slab", "IfcSlab", "structural", ("Qto_BaseQuantities",)),
        ("T-BEAM", "Beam", "IfcBeam", "structural", ("Qto_BaseQuantities",)),
        ("T-COL", "Column", "IfcColumn", "structural", ("Qto_BaseQuantities",)),
        ("T-FOOT", "Pad footing", "IfcFooting", "structural", ("Qto_BaseQuantities",)),
        ("T-WALL", "Wall", "IfcWall", "architecture", ("Qto_BaseQuantities",)),
        ("T-DOOR", "Door", "IfcDoor", "architecture", ("Qto_BaseQuantities",)),
        ("T-REBAR", "Reinforcing bar", "IfcReinforcingBar", "structural", ("Pset_ReinforcingBar",)),
        ("T-OPEN", "Opening", "IfcOpeningElement", "architecture", ("Qto_BaseQuantities",)),
        ("T-COVER", "Roof covering", "IfcCovering", "architecture", ("Qto_BaseQuantities",)),
    )
    for type_id, name, ifc_class, discipline, psets in types:
        model.add_type(ElementTypeDefinition(type_id, name, ifc_class, discipline, property_set_ids=psets))
    model.add_spatial_container(SpatialContainer("SITE", "Site", SpatialKind.SITE))
    model.add_spatial_container(SpatialContainer("BLDG", "Building", SpatialKind.BUILDING, "SITE"))
    model.add_spatial_container(SpatialContainer("L1", "Level 1", SpatialKind.STOREY, "BLDG",
                                                 elevation=_q(model, 0, "m")))
    for material_id, name, category in (("M-C30", "C30/37 Concrete", "concrete"),
                                        ("M-BLK", "200mm blockwork", "masonry"),
                                        ("M-XPS", "XPS insulation", "insulation"),
                                        ("M-STEEL", "B420D reinforcement", "steel")):
        model.add_material(MaterialDefinition(material_id, name, category, {},
                                              source_refs=("model-export-001",)))

    def add(element_id, type_id, name, props, pset="Qto_BaseQuantities", materials=()):
        model.add_element(BIMElement(element_id, type_id, name, "L1", {pset: props},
                                     source_refs=("model-export-001",)))
        for material in materials:
            material_id, role, thickness = material
            model.assign_material(MaterialAssignment(
                element_id, material_id, role,
                thickness=_q(model, thickness, "m") if thickness is not None else None,
                layer_index=0 if thickness is not None else None))

    add("SLAB-1", "T-SLAB", "Roof slab", {"Length": _q(model, 6, "m"), "Width": _q(model, 4, "m"),
                                          "Thickness": _q(model, 0.2, "m"), "NetArea": _q(model, 24, "m2")},
        materials=(("M-C30", "primary", None),))
    add("BEAM-1", "T-BEAM", "Beam B1", {"Length": _q(model, 6, "m"), "Width": _q(model, 0.3, "m"),
                                        "Depth": _q(model, 0.6, "m")},
        materials=(("M-C30", "primary", None),))
    add("COL-1", "T-COL", "Column C1", {"Width": _q(model, 0.4, "m"), "Depth": _q(model, 0.4, "m"),
                                        "Height": _q(model, 3, "m")},
        materials=(("M-C30", "primary", None),))
    add("FOOT-1", "T-FOOT", "Footing F1", {"Length": _q(model, 2, "m"), "Width": _q(model, 2, "m"),
                                           "Depth": _q(model, 0.5, "m")},
        materials=(("M-C30", "primary", None),))
    add("WALL-1", "T-WALL", "Concrete wall", {"Length": _q(model, 5, "m"), "Height": _q(model, 3, "m"),
                                              "Thickness": _q(model, 0.2, "m")},
        materials=(("M-C30", "primary", None),))
    add("WALL-2", "T-WALL", "Block wall", {"Length": _q(model, 4, "m"), "Height": _q(model, 3, "m"),
                                           "Thickness": _q(model, 0.2, "m")},
        materials=(("M-BLK", "primary", None),))
    add("OPEN-1", "T-OPEN", "Door opening", {"Width": _q(model, 1, "m"), "Height": _q(model, 2.1, "m")})
    add("DOOR-1", "T-DOOR", "Door D1", {"Width": _q(model, 1, "m"), "Height": _q(model, 2.1, "m")})
    add("COVER-1", "T-COVER", "Roof insulation", {"Length": _q(model, 6, "m"), "Width": _q(model, 4, "m")},
        materials=(("M-XPS", "insulation", 0.05),))
    add("RB-1", "T-REBAR", "Beam main bars", {"NominalDiameter": _q(model, 16, "mm"), "BarCount": 6,
                                              "BarLength": _q(model, 5.6, "m")},
        pset="Pset_ReinforcingBar", materials=(("M-STEEL", "reinforcement", None),))
    model.add_relationship(BIMRelationship("WALL-1", "hosts", "OPEN-1"))
    return model


@pytest.fixture
def demo_model():
    return build_demo_model()


@pytest.fixture
def demo_takeoff_options():
    return TakeoffOptions(beam_top_deduction_m=0.12)


@pytest.fixture
def demo_excavation():
    return (ExcavationZone("PIT-F1", 2, 2, 1.2, working_space_m=0.3, side_slope_hv=0.5,
                           bedding_thickness_m=0.1, concrete_element_ids=("FOOT-1",),
                           soil_type="sandy", source_ref="soil-report-01"),)


@pytest.fixture
def demo_rebar_schedule():
    return {"BEAM-1": (RebarScheduleEntry("BEAM-1", 12, 20, 6.0, mark="B1-01", grade="B420D",
                                         source_ref="bar-bending-schedule-01"),)}


@pytest.fixture
def demo_library():
    library = ResourceLibrary()
    library.add_supplier(Supplier("SUP-1", "Ready-mix and materials supplier", "مورد", source_ref="quote-2026-12-01"))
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
    library.add_resource(Resource("R-XPS", "material", "XPS 50mm", "m2", 85, "EGP",
                                  "quote-2026-12-01", date(2026, 11, 1), supplier_id="SUP-1"))
    library.add_resource(Resource("R-INS", "labour", "Insulation fixer", "hr", 55, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-EXC", "equipment", "Excavator", "hr", 400, "EGP",
                                  "plant-rate-2026", date(2026, 1, 1)))
    library.add_resource(Resource("R-GANG", "labour", "General gang", "hr", 50, "EGP",
                                  "labour-rate-2026", date(2026, 1, 1)))
    library.add_productivity(Productivity("CONC|slab|C30", "item_key", "m3", 12.0,
                                          crew=(CrewLine("R-CONC-CREW", 4),), equipment=(CrewLine("R-PUMP", 1),),
                                          material_consumption={"R-CONC": 1.02}))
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
    library.add_productivity(Productivity("insulation", "category", "m2", 20.0,
                                          crew=(CrewLine("R-INS", 2),), material_consumption={"R-XPS": 1.10}))
    library.add_productivity(Productivity("earthworks", "category", "m3", 40.0,
                                          crew=(CrewLine("R-GANG", 2),), equipment=(CrewLine("R-EXC", 1),)))
    library.add_productivity(Productivity("openings", "category", "nr", 4.0, crew=(CrewLine("R-MASON", 2),)))
    return library


@pytest.fixture
def demo_rate_book():
    return RateBook((MarketRate("FORM|beam", "m2", 95.0, "EGP", "market-rate-survey-2026-12", date(2026, 12, 1)),))


@pytest.fixture
def demo_calendar():
    return ProjectCalendar("egypt-sun-thu", (6, 0, 1, 2, 3))


@pytest.fixture
def demo_dependencies():
    return {
        "EXCAV|sandy": (),
        "BACKFILL|granular": (Dependency("EXCAV|sandy"),),
        "DISPOSAL|surplus": (Dependency("EXCAV|sandy"),),
        "CONC|footing|C30": (Dependency("EXCAV|sandy"),),
        "CONC|column|C30": (Dependency("CONC|footing|C30"),),
        "CONC|beam|C30": (Dependency("CONC|column|C30"),),
        "CONC|slab|C30": (Dependency("CONC|beam|C30"),),
        "CONC|wall|C30": (Dependency("CONC|slab|C30"),),
    }


# --------------------------------------------------------------------------
# Live protocol fixtures. Each one starts an independent implementation of the
# protocol (amqtt broker, asyncua server, pymodbus server) on a free local port.
# The tests that use them are skipped when that implementation is not installed.
# --------------------------------------------------------------------------
import asyncio
import socket
import threading


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class _MqttBrokerThread:
    def __init__(self, port):
        self.port = port
        self.loop = asyncio.new_event_loop()
        self.broker = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        from amqtt.broker import Broker

        asyncio.set_event_loop(self.loop)
        config = {"listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{self.port}"}},
                  "sys_interval": 0, "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
                  "topic-check": {"enabled": False}}
        self.broker = Broker(config, loop=self.loop)
        self.loop.run_until_complete(self.broker.start())
        self.ready.set()
        self.loop.run_forever()

    def start(self):
        self.thread.start()
        if not self.ready.wait(15):
            raise RuntimeError("MQTT broker did not start")

    def stop(self):
        try:
            future = asyncio.run_coroutine_threadsafe(self.broker.shutdown(), self.loop)
            future.result(15)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture(scope="module")
def mqtt_broker():
    pytest.importorskip("amqtt", reason="amqtt broker not installed; live MQTT exchange not run")
    port = _free_port()
    broker = _MqttBrokerThread(port)
    broker.start()
    yield {"host": "127.0.0.1", "port": port}
    broker.stop()


class _OpcUaServerThread:
    def __init__(self, port):
        self.port = port
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.node_ids = {}
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except RuntimeError:
            pass  # the loop is stopped deliberately during teardown

    async def _main(self):
        from asyncua import Server, ua

        server = Server()
        await server.init()
        server.set_endpoint(f"opc.tcp://127.0.0.1:{self.port}/freeopcua/server/")
        index = await server.register_namespace("http://continuum.example/twin")
        plant = await server.nodes.objects.add_object(index, "Plant")
        pressure = await plant.add_variable(ua.NodeId("DischargePressure", index), "DischargePressure", 4.25)
        await pressure.set_writable()
        temperature = await plant.add_variable(ua.NodeId("BearingTemperature", index), "BearingTemperature", 61.5)
        await temperature.set_writable()
        self.node_ids = {"pressure": pressure.nodeid.to_string(),
                         "temperature": temperature.nodeid.to_string()}
        async with server:
            self.ready.set()
            await asyncio.Event().wait()

    def start(self):
        self.thread.start()
        if not self.ready.wait(20):
            raise RuntimeError("OPC UA server did not start")

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture(scope="module")
def opcua_server():
    pytest.importorskip("asyncua", reason="asyncua server not installed; live OPC UA exchange not run")
    port = _free_port()
    server = _OpcUaServerThread(port)
    server.start()
    yield {"host": "127.0.0.1", "port": port, "path": "/freeopcua/server/", "nodes": server.node_ids}
    server.stop()


class _ModbusServerThread:
    def __init__(self, port):
        self.port = port
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except RuntimeError:
            pass  # the loop is stopped deliberately during teardown

    async def _main(self):
        from pymodbus.datastore import (ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext)
        from pymodbus.server import StartAsyncTcpServer

        holding = [0] * 100
        holding[1] = 1234
        holding[2], holding[3] = 0x41AC, 0x0000   # 21.5 as float32, big word order
        coils = [0] * 20
        coils[1] = 1
        inputs = [0] * 20
        inputs[1] = 777
        context = ModbusServerContext(
            devices=ModbusDeviceContext(hr=ModbusSequentialDataBlock(1, holding),
                                        co=ModbusSequentialDataBlock(1, coils),
                                        di=ModbusSequentialDataBlock(1, inputs),
                                        ir=ModbusSequentialDataBlock(1, inputs)),
            single=True)
        asyncio.create_task(StartAsyncTcpServer(context=context, address=("127.0.0.1", self.port)))
        await asyncio.sleep(0.3)
        self.ready.set()
        await asyncio.Event().wait()

    def start(self):
        self.thread.start()
        if not self.ready.wait(15):
            raise RuntimeError("Modbus server did not start")

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture(scope="module")
def modbus_server():
    pytest.importorskip("pymodbus", reason="pymodbus server not installed; live Modbus exchange not run")
    port = _free_port()
    server = _ModbusServerThread(port)
    server.start()
    yield {"host": "127.0.0.1", "port": port}
    server.stop()
