# SPDX-License-Identifier: GPL-3.0-or-later
"""Regenerates the drawings in this folder with ezdxf - a writer that is not ours.

    python -m pip install ezdxf==1.4.5
    python unified_bim/tests/fixtures/make_ezdxf_fixtures.py

The .dxf files next to this script are committed so the test suite stays
standard-library only: it reads files ezdxf wrote, without needing ezdxf
installed. This script is the only place ezdxf is used, and the tests compare
against the values written here, not against what our reader returns.
"""
import sys
from pathlib import Path

import ezdxf

HERE = Path(__file__).resolve().parent
STAMP = f"ezdxf {ezdxf.__version__}"


def entities(path):
    """One drawing holding every entity kind our reader claims to handle."""
    doc = ezdxf.new("R2018", setup=False)          # AC1032
    doc.header["$INSUNITS"] = 4                    # millimetres
    doc.header["$LASTSAVEDBY"] = STAMP
    doc.appids.add("EZDXF_STAMP")                  # an xdata stamp, since R2000 drops $LASTSAVEDBY
    msp = doc.modelspace()
    for name in ("F-SPLINE", "F-ELLIPSE", "F-MTEXT", "F-POLY", "F-MISC", "A-WALL"):
        doc.layers.add(name)

    # SPLINE: control points below; a fit-point spline through four points.
    msp.add_spline(fit_points=[(0, 0), (1000, 1000), (2000, 0), (3000, 1000)], dxfattribs={"layer": "F-SPLINE"})
    # ELLIPSE: centre (5000,0), major axis 2000 along +X, ratio 0.5 -> a 2000 x 1000 ellipse.
    msp.add_ellipse((5000, 0), major_axis=(2000, 0), ratio=0.5, dxfattribs={"layer": "F-ELLIPSE"})
    # MTEXT: two paragraphs, an explicit line break and a formatting code.
    msp.add_mtext("DUCT 600x400 BOD=+2600\\Psecond line \\fArial;styled", dxfattribs={"layer": "F-MTEXT",
                                                                                    "insert": (0, -2000)})
    # POLYLINE with real VERTEX children (the old-style polyline, not LWPOLYLINE).
    msp.add_polyline2d([(0, 4000), (3000, 4000), (3000, 6000), (0, 6000)], close=True,
                       dxfattribs={"layer": "F-POLY"})
    # POLYLINE 3D: z is carried on the vertices; our reader takes x/y and counts the entity.
    msp.add_polyline3d([(0, 7000, 0), (1000, 7000, 500)], dxfattribs={"layer": "F-POLY"})
    # The plain kinds, for completeness.
    msp.add_line((0, 9000), (12000, 9000), dxfattribs={"layer": "F-MISC"}).set_xdata(
        "EZDXF_STAMP", [(1000, STAMP)])
    msp.add_lwpolyline([(0, 9500), (1200, 9500), (1200, 9700), (0, 9700)], close=True,
                       dxfattribs={"layer": "F-MISC"})
    msp.add_circle((6000, 9500), 300, dxfattribs={"layer": "F-MISC"})
    msp.add_arc((8000, 9500), 300, 0, 90, dxfattribs={"layer": "F-MISC"})
    msp.add_text("صالة", height=150, dxfattribs={"layer": "F-MISC", "insert": (2000, 5000)})
    # Two faces 200 apart on a wall layer: the model has to turn this into one 200 mm wall,
    # from (0,-5000) to (5000,-5000), in a drawing ezdxf wrote and not this package.
    msp.add_line((0, -5000), (5000, -5000), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, -5200), (5000, -5200), dxfattribs={"layer": "A-WALL"})
    doc.saveas(path)


def blocks(path):
    """A block and a rotated, scaled insert of it, in the R2000 file format."""
    doc = ezdxf.new("R2000", setup=False)          # AC1015, the format our writer emits
    doc.header["$INSUNITS"] = 4
    doc.header["$LASTSAVEDBY"] = STAMP
    doc.appids.add("EZDXF_STAMP")
    msp = doc.modelspace()
    doc.layers.add("F-INSERT")
    door = doc.blocks.new("DOOR900")
    door.add_line((0, 0), (900, 0))
    door.add_arc((0, 0), 900, 0, 90)
    # The insert is scaled by 2 and turned 90 degrees, so the 900 line lies along +Y from (1000, 1000).
    msp.add_blockref("DOOR900", (1000, 1000), dxfattribs={"layer": "F-INSERT", "xscale": 2, "yscale": 2,
                                                          "rotation": 90}).set_xdata("EZDXF_STAMP", [(1000, STAMP)])
    doc.saveas(path)


def main():
    entities(HERE / "ezdxf_entities_r2018.dxf")
    blocks(HERE / "ezdxf_block_r2000.dxf")
    print("wrote", HERE / "ezdxf_entities_r2018.dxf", HERE / "ezdxf_block_r2000.dxf")


if __name__ == "__main__":
    sys.exit(main())
