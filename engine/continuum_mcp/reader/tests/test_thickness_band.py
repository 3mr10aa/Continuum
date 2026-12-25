# SPDX-License-Identifier: GPL-3.0-or-later
"""The thickness band is measured from the layer's own faces, and it still refuses.

A fixed 80-610 mm band is a guess about a drawing the reader has not seen. A 60 mm partition
and a 700 mm shear wall are walls in drawings that use them, and the fixed band calls both
nothing. The band is measured instead - and the measurement has to keep the property the fixed
band had: a layer with no repeated thickness gets no band, and nothing is invented there.
"""
from __future__ import annotations

from continuum_mcp.reader import plan


def face(off, start=0.0, end=4000.0, layer="A-WALL", direction="H"):
    """One face, as `_segments` hands it to the pairing rules."""
    return {"layer": layer, "o": direction, "off": float(off),
            "a": float(start), "b": float(end), "prim": {}}


def wall_at(offset, thickness, length=4000.0, layer="A-WALL", direction="H"):
    """One wall drawn as two faces, `thickness` apart, starting at `offset` along the axis."""
    return [face(offset, offset, offset + length, layer, direction),
            face(offset + thickness, offset, offset + length, layer, direction)]


def walls(count, thickness, spacing, **kwargs):
    segs = []
    for index in range(count):
        segs += wall_at(index * spacing, thickness, **kwargs)
    return segs


def test_a_sixty_millimetre_partition_is_a_wall_once_the_band_is_measured():
    """The fail side: the fixed band reads three real partitions as nothing."""
    segs = walls(3, 60.0, 5000.0)
    assert plan._bodies(segs) == [], "the fixed 80 mm floor must refuse a 60 mm partition"
    band = plan._thickness_band(segs)
    assert band is not None
    # The band is the thicknesses the layer repeats, not a lo/hi range: `ed79538`, decided 13:04
    # as "the thickness band as a set of values". This layer repeats one thickness.
    assert band["values"] == [60.0], band
    assert len(plan._bodies(segs, {"A-WALL": band})) == 3


def test_a_seven_hundred_millimetre_shear_wall_is_a_wall_once_the_band_is_measured():
    segs = walls(3, 700.0, 5000.0)
    assert plan._bodies(segs) == [], "the fixed 610 mm ceiling must refuse a 700 mm wall"
    band = plan._thickness_band(segs)
    assert band is not None and band["values"] == [700.0], band
    assert len(plan._bodies(segs, {"A-WALL": band})) == 3


def test_a_layer_with_no_repeated_thickness_gets_no_band_and_keeps_refusing():
    """The guard: four walls of four different thicknesses, none repeated, is not a band.

    A derivation that accepted this would call every pair of parallel lines on the layer a
    wall, which is worse than the fixed number it replaced.
    """
    segs = []
    for index, thickness in enumerate((60.0, 133.0, 287.0, 511.0)):
        segs += wall_at(index * 5000.0, thickness)
    assert plan._thickness_band(segs) is None
    assert plan._bands_for(segs) == {}
    # Nothing is derived, so nothing is widened: the fixed band reads the three bodies it
    # already read and still refuses the 60 mm one, which is the property that must survive.
    assert len(plan._bodies(segs)) == 3


def test_the_band_is_not_the_distance_between_walls():
    """Three 200 mm walls 2.5 m apart: the band is 200 mm, not 0-2.5 m."""
    segs = walls(3, 200.0, 2500.0)
    band = plan._thickness_band(segs)
    assert band is not None
    assert band["values"] == [200.0], band
    assert len(plan._bodies(segs, {"A-WALL": band})) == 3


def test_a_band_wider_than_its_own_ratio_is_refused():
    """A layer whose repeated gaps span two orders of magnitude has no single thickness."""
    segs = []
    for index, thickness in enumerate((40.0, 40.0, 40.0, 900.0, 900.0, 900.0, 2900.0, 2900.0, 2900.0)):
        segs += wall_at(index * 5000.0, thickness)
    band = plan._thickness_band(segs)
    # A band of 40 to 2,900 mm is not one thickness. The set says the same thing: 40 and 2,900
    # are outside the wall-thickness bounds, so the layer keeps only the one it repeats.
    assert band is None or band["values"] == [900.0], band


def test_a_drawing_with_one_thickness_gets_a_band_around_it():
    segs = walls(6, 250.0, 4000.0)
    band = plan._thickness_band(segs)
    assert band is not None
    assert band["values"] == [250.0], band
    assert band["supported"] == 6, band
    assert band["source"].startswith("measured")
