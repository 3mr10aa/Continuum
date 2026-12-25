"""An IFC model's own length unit is read, not assumed.

The reader multiplied every footprint by 1000, on the assumption that a model is in metres.
`ifc43-infra-bridge` declares `IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)` and its walls are
20,000 mm by 450 mm in the file: multiplied by 1000 they became 20 km by 450 m, which is not a
building and was reported as one for an hour.

The tests below put the same physical wall in three files - one declaring metres, one
millimetres, one centimetres - and require the same millimetres out of all three. The last test
is the unit this build cannot convert: the counts stay and the measurements are refused by name.
"""

import sys

import pytest

from continuum_mcp.programs.unified.ifc_worker import _length_unit
from continuum_mcp.reader import drawing as drawing_module


class Unit:
    """The fields the reader asks an IFC unit for."""

    def __init__(self, kind="IfcSIUnit", prefix=None, name="METRE", unit_type="LENGTHUNIT"):
        self._kind, self.Prefix, self.Name, self.UnitType = kind, prefix, name, unit_type

    def is_a(self, kind=None):
        return self._kind if kind is None else self._kind == kind


class ConversionUnit(Unit):
    """A foot or an inch: a value in an SI unit, and which SI unit it is a value in."""

    def __init__(self, name, value, si_prefix=None, with_factor=True):
        super().__init__(kind="IfcConversionBasedUnit", name=name)
        if not with_factor:
            return
        factor = type("Factor", (), {})()
        factor.ValueComponent = type("Value", (), {"wrappedValue": value})()
        factor.UnitComponent = Unit(prefix=si_prefix)
        self.ConversionFactor = factor


class Units:
    def __init__(self, units):
        self.Units = units


class Project:
    def __init__(self, units):
        self.UnitsInContext = Units(units) if units is not None else None


class Model:
    def __init__(self, projects):
        self._projects = projects

    def by_type(self, name):
        return self._projects if name == "IfcProject" else []


def test_a_millimetre_model_is_one_millimetre_per_unit():
    unit = _length_unit(Model([Project([Unit(prefix="MILLI")])]))
    assert unit["mm_per_unit"] == 1.0
    assert "MILLI" in unit["source"]


def test_a_metre_model_is_a_thousand_millimetres_per_unit():
    assert _length_unit(Model([Project([Unit(prefix=None)])]))["mm_per_unit"] == 1000.0


def test_a_centimetre_model_is_ten():
    assert _length_unit(Model([Project([Unit(prefix="CENTI")])]))["mm_per_unit"] == 10.0


def test_the_ratio_is_the_number_the_unit_means():
    """Metre 1,000, millimetre 1, centimetre 10, inch 25.4, foot 304.8 - as ratios, so a wrong
    factor shows up as a wrong number rather than hiding inside a match."""
    assert _length_unit(Model([Project([Unit(prefix=None)])]))["mm_per_unit"] == 1000.0
    assert _length_unit(Model([Project([Unit(prefix="MILLI")])]))["mm_per_unit"] == 1.0
    assert _length_unit(Model([Project([Unit(prefix="CENTI")])]))["mm_per_unit"] == 10.0
    inch = _length_unit(Model([Project([ConversionUnit("INCH", 0.0254)])]))
    foot = _length_unit(Model([Project([ConversionUnit("FOOT", 0.3048)])]))
    assert inch["mm_per_unit"] == 25.4
    assert foot["mm_per_unit"] == 304.8


def test_a_unit_this_build_cannot_convert_is_named_rather_than_guessed():
    unreadable = _length_unit(Model([Project([ConversionUnit("FOOT", None, with_factor=False)])]))
    assert unreadable["mm_per_unit"] is None
    assert "FOOT" in unreadable["reason"]
    nothing = _length_unit(Model([Project(None)]))
    assert nothing["mm_per_unit"] is None
    assert "no length unit" in nothing["reason"]


def _record(footprint, unit):
    return {"exit_code": 0, "products": [{"type": "IFCWALL", "guid": "W1",
                                          "footprint": footprint}],
            "length_unit": unit}


@pytest.mark.parametrize("unit, factor", [
    ({"mm_per_unit": 1000.0}, 1000.0),
    ({"mm_per_unit": 1.0}, 1.0),
    ({"mm_per_unit": 10.0}, 10.0),
    ({"mm_per_unit": 25.4}, 25.4),
    ({"mm_per_unit": 304.8}, 304.8),
])
def test_the_same_wall_in_metres_millimetres_and_centimetres_reads_the_same(
        tmp_path, monkeypatch, unit, factor):
    """One wall, 20 m by 450 mm. In a metre file it is written 20 by 0.45; in a millimetre file
    20,000 by 450; in a centimetre file 2,000 by 45. All three are 20,000 by 450 in millimetres.
    """
    size = 20000.0 / factor
    thick = 450.0 / factor
    footprint = [[0.0, 0.0], [size, 0.0], [size, thick], [0.0, thick], [0.0, 0.0]]
    record = _record(footprint, unit)
    monkeypatch.setattr("continuum_mcp.programs.unified.ifc_reader.read_ifc",
                        lambda path: record)
    path = tmp_path / "wall.ifc"
    path.write_text("ISO-10303-21;", encoding="utf-8")
    read = drawing_module._from_ifc(path)
    xs = [q[0] for prim in read.prims for q in prim["pts"]]
    ys = [q[1] for prim in read.prims for q in prim["pts"]]
    assert round(max(xs) - min(xs), 3) == 20000.0
    assert round(max(ys) - min(ys), 3) == 450.0
    assert read.meta["units"] == "mm"


def test_an_unconvertible_unit_keeps_the_counts_and_refuses_the_measurement(tmp_path, monkeypatch):
    record = _record([[0.0, 0.0], [20.0, 0.0], [20.0, 0.45], [0.0, 0.45], [0.0, 0.0]],
                     {"mm_per_unit": None, "reason": "the file declares FOOT, which this reader "
                                                     "does not convert"})
    monkeypatch.setattr("continuum_mcp.programs.unified.ifc_reader.read_ifc", lambda path: record)
    path = tmp_path / "feet.ifc"
    path.write_text("ISO-10303-21;", encoding="utf-8")
    read = drawing_module._from_ifc(path)
    assert len(read.prims) == 1
    assert read.meta["units"] == "unknown"
    assert read.meta["units_detail"]["unit_unknown"] is True
    assert any("could not be converted" in note for note in read.notes)
