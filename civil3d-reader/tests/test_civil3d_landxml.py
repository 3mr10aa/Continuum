"""Tests for the Civil 3D LandXML reader, built to the 420-class ledger.

Three independent checks, none of which shares code with the parser:

1. `expat` streams the file and counts start tags by name (a second XML parser).
2. A raw-text regex counts `<Tag` occurrences (no parser at all).
3. The element counts the Civil line's own fetching step reported, quoted in the
   test as the external figure they are.

Plus the accounting identity that matters to Amr: read + refused + container
equals the element total, so no element is unaccounted for.

Run:  python3 -m unittest discover -s tests -v
"""

import csv
import os
import re
import sys
import unittest
import xml.parsers.expat

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)          # .../civil3d-reader
sys.path.insert(0, PKG)

import readers                                   # noqa: E402
from readers import canonical, civil3d_landxml   # noqa: E402

CIV = os.path.join(PKG, "samples", "civil3d")
PROFILES = os.path.join(CIV, "GSG_features_profiles-9982655d.xml")
CORRIDORS = os.path.join(CIV, "GSG_features_corridors-b0fd192a.xml")
PIPES = os.path.join(CIV, "GSG_features_pipe_networks-f20ab1e5.xml")
LEDGER = os.path.join(CIV, "READER-LEDGER-10dd02da.csv")


def expat_counts(path):
    """Second XML parser: count start tags by local name."""
    counts = {}
    p = xml.parsers.expat.ParserCreate()

    def start(name, attrs):
        local = name.rsplit(":", 1)[-1]
        counts[local] = counts.get(local, 0) + 1

    p.StartElementHandler = start
    with open(path, "rb") as fh:
        p.ParseFile(fh)
    return counts


def regex_counts(path):
    """No parser at all: count '<Tag' openings in the raw text."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    counts = {}
    for m in re.finditer(r"<([A-Za-z][A-Za-z0-9_.-]*)", text):
        tag = m.group(1)
        counts[tag] = counts.get(tag, 0) + 1
    return counts


class Accounting(unittest.TestCase):
    """Every element instance lands in exactly one bucket, three ways over."""

    def check(self, path):
        doc = civil3d_landxml.read(path)
        c = doc["counts"]
        self.assertEqual(c["elements_read"] + c["elements_refused"] + c["elements_container"],
                         c["elements_total"], "read + refused + container != total")
        exp = expat_counts(path)
        self.assertEqual(c["elements_total"], sum(exp.values()), "total vs expat")
        self.assertEqual(c["elements_by_name"], dict(sorted(exp.items())),
                         "per-element counts vs expat")
        return doc, exp

    def test_profiles(self):
        self.check(PROFILES)

    def test_corridors(self):
        self.check(CORRIDORS)

    def test_pipes(self):
        self.check(PIPES)

    def test_regex_agrees_on_the_elements_that_matter(self):
        for path in (PROFILES, CORRIDORS, PIPES):
            doc = civil3d_landxml.read(path)
            by_name = doc["counts"]["elements_by_name"]
            raw = regex_counts(path)
            for tag in ("CrossSect", "Parcel", "Alignment", "Surface", "Pipe",
                        "Struct", "CgPoint", "Profile"):
                self.assertEqual(by_name.get(tag, 0), raw.get(tag, 0),
                                 "%s in %s" % (tag, os.path.basename(path)))


class ExternalCounts(unittest.TestCase):
    """The figures the Civil line's fetching step reported, checked as given."""

    def test_profiles_external_figures(self):
        doc = civil3d_landxml.read(PROFILES)
        by = doc["counts"]["elements_by_name"]
        self.assertEqual(by["Alignments"], 1)     # one Alignments container
        self.assertEqual(by["Profile"], 1)        # one Profile element
        self.assertEqual(by["Parcel"], 5)
        self.assertEqual(by["CgPoints"], 5)       # five CgPoints containers
        self.assertEqual(by["CrossSect"], 117)

    def test_corridors_external_figures(self):
        doc = civil3d_landxml.read(CORRIDORS)
        by = doc["counts"]["elements_by_name"]
        self.assertEqual(by["Surface"], 2)
        self.assertEqual(by["CrossSect"], 68)

    def test_pipes_external_figures(self):
        doc = civil3d_landxml.read(PIPES)
        by = doc["counts"]["elements_by_name"]
        self.assertEqual(by["Pipe"], 5)
        self.assertEqual(by["Struct"], 7)
        self.assertEqual(by["Parcel"], 5)
        self.assertEqual(by["CrossSect"], 1)


class Refusals(unittest.TestCase):
    def test_refusals_name_the_ledger_rows(self):
        doc = civil3d_landxml.read(PROFILES)
        refusals = {r["element"]: r for r in doc["unparsed"]}
        self.assertEqual(set(refusals), {"CrossSect", "Parcel"})
        cross = [x["row"] for x in refusals["CrossSect"]["ledger"]]
        parcel = [x["row"] for x in refusals["Parcel"]["ledger"]]
        self.assertEqual(cross, [14, 15, 16, 17, 20, 417])
        self.assertEqual(parcel, [18, 19])
        self.assertEqual(refusals["CrossSect"]["count"], 117)
        self.assertEqual(refusals["Parcel"]["count"], 5)

    def test_refused_subtree_children_are_counted_not_dropped(self):
        doc = civil3d_landxml.read(PROFILES)
        cross = [r for r in doc["unparsed"] if r["element"] == "CrossSect"][0]
        self.assertIn("CrossSectSurf", cross["children_refused_with_it"])
        self.assertIn("PntList2D", cross["children_refused_with_it"])

    def test_roadway_is_present_and_refused_by_name(self):
        # The corridors export does contain a Roadway; it is refused, and named.
        doc = civil3d_landxml.read(CORRIDORS)
        by = doc["counts"]["elements_by_name"]
        self.assertEqual(by["Roadway"], 1)
        roadway = [r for r in doc["unparsed"] if r["element"] == "Roadway"][0]
        self.assertEqual(roadway["count"], 1)
        self.assertEqual(roadway["ledger"][0]["row"], None)   # no ledger row exists
        self.assertIn("not in the reader's read set", roadway["reason"])

    def test_external_point_files_are_named(self):
        doc = civil3d_landxml.read(CORRIDORS)
        names = {r["element"] for r in doc["unparsed"]}
        self.assertIn("PointFiles", names)

    def test_unknown_element_is_refused_by_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "odd.xml")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write('<LandXML version="1.1"><Units><Metric linearUnit="meter"/></Units>'
                         '<Alignments><Alignment name="A"><CoordGeom>'
                         '<Line><Start>0 0</Start><End>1 1</End></Line>'
                         '</CoordGeom></Alignment></Alignments>'
                         '<BrandNewFeature name="x"><Child a="1"/></BrandNewFeature></LandXML>')
            doc = civil3d_landxml.read(p)
            names = {r["element"] for r in doc["unparsed"]}
            self.assertEqual(names, {"BrandNewFeature"})
            self.assertEqual(doc["counts"]["alignments"], 1)

    def test_non_landxml_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "x.xml")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("<html><body>not landxml</body></html>")
            with self.assertRaises(civil3d_landxml.LandXmlError):
                civil3d_landxml.read(p)


class Reads(unittest.TestCase):
    def test_pipes_and_structures_carry_their_data(self):
        doc = civil3d_landxml.read(PIPES)
        net = doc["data"]["pipe_networks"][0]
        self.assertEqual(net["name"], "Network - (1)")
        self.assertEqual(net["pipeNetType"], "storm")
        self.assertEqual(len(net["pipes"]), 5)
        self.assertEqual(len(net["structures"]), 7)
        pipe = net["pipes"][0]
        self.assertEqual(pipe["name"], "Pipe - (2)")
        self.assertEqual(pipe["section"]["type"], "CircPipe")
        self.assertEqual(pipe["section"]["attrs"]["diameter"], "18.")
        self.assertEqual(pipe["length"], 129.64339551)
        self.assertEqual(pipe["refStart"], "Structure - (2)")
        struct = net["structures"][0]
        self.assertEqual(struct["section"]["type"], "CircStruct")
        self.assertEqual(struct["section"]["attrs"]["diameter"], "48.")
        self.assertEqual(struct["elevRim"], 97.87162221)
        self.assertEqual(len(struct["inverts"]), 2)

    def test_pipe_references_resolve(self):
        doc = civil3d_landxml.read(PIPES)
        self.assertEqual(doc["counts"]["dangling_pipe_refs"], 0)

    def test_alignment_geometry_is_read(self):
        doc = civil3d_landxml.read(PROFILES)
        al = [a for a in doc["data"]["alignments"] if a["name"] == "Conway Farms Drive"][0]
        self.assertEqual(al["length"], 1627.9911759)
        types = [g["type"] for g in al["geometry"]]
        self.assertIn("Line", types)
        self.assertIn("Curve", types)
        line = [g for g in al["geometry"] if g["type"] == "Line"][0]
        self.assertEqual(line["start"], [21331.41473847, 20217.28854483])
        self.assertEqual(line["end"], [21201.48866028, 20216.84509917])
        curve = [g for g in al["geometry"] if g["type"] == "Curve"][0]
        self.assertEqual(curve["attrs"]["radius"], "320.00000202")
        self.assertIn("center", curve)

    def test_profiles_are_read(self):
        doc = civil3d_landxml.read(PROFILES)
        self.assertEqual(doc["counts"]["profiles"], 1)
        with_profile = [a for a in doc["data"]["alignments"] if a["profiles"]]
        self.assertEqual(len(with_profile), 1)
        prof = with_profile[0]["profiles"][0]
        self.assertEqual(prof["name"], "East-west Drive")
        self.assertIsNotNone(prof["surface_profile"])
        self.assertTrue(len(prof["surface_profile"]["points"]) > 0)

    def test_surface_points_and_faces_are_all_kept(self):
        doc = civil3d_landxml.read(CORRIDORS)
        by = doc["counts"]["elements_by_name"]
        self.assertEqual(doc["counts"]["surface_points"], by["P"])
        self.assertEqual(doc["counts"]["surface_faces"], by["F"])
        self.assertEqual(sum(len(s["definition"]["points"]) for s in doc["data"]["surfaces"]), by["P"])
        self.assertEqual(sum(len(s["definition"]["faces"]) for s in doc["data"]["surfaces"]), by["F"])
        s = doc["data"]["surfaces"][0]
        self.assertEqual(s["definition"]["surfType"], "TIN")

    def test_units_and_producer(self):
        doc = civil3d_landxml.read(PIPES)
        self.assertEqual(doc["data"]["units"]["system"], "Imperial")
        self.assertEqual(doc["data"]["units"]["linearUnit"], "foot")
        self.assertEqual(doc["program_version"], "Autodesk Civil 3D")
        self.assertEqual(doc["file"]["landxml_version"], "1.1")


class Ledger(unittest.TestCase):
    def test_baked_mapping_matches_the_ledger_csv(self):
        with open(LEDGER, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 420)
        by = {}
        for i, r in enumerate(rows):
            m = re.search(r"handler exists for ([A-Za-z/]+)", r["why"])
            if m and r["design_behaviour"] == "reads":
                for el in m.group(1).split("/"):
                    if el:
                        by.setdefault(el, []).append((i, r["cpp_class"], "reads"))
            named = r["named_type_in_refusal"]
            if named and named != "-":
                by.setdefault(named, []).append((i, r["cpp_class"], r["design_behaviour"]))
        for el, entries in by.items():
            self.assertIn(el, civil3d_landxml.ELEMENT_LEDGER, "missing from the reader")
            self.assertEqual([(a, b) for a, b, _ in civil3d_landxml.ELEMENT_LEDGER[el]],
                             [(a, b) for a, b, _ in entries], el)

    def test_ledger_counts_add_up(self):
        with open(LEDGER, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        reads = [r for r in rows if r["design_behaviour"] == "reads"]
        refused = [r for r in rows if r["design_behaviour"].startswith("refused")]
        silent = [r for r in rows if r["design_behaviour"] == "silently passes"]
        self.assertEqual(len(reads), 14)
        self.assertEqual(len(refused), 10)
        self.assertEqual(len(silent), 396)
        self.assertEqual(len(reads) + len(refused) + len(silent), 420)


class Contract(unittest.TestCase):
    def test_document_shape(self):
        doc = civil3d_landxml.read(PIPES)
        self.assertTrue(canonical.check(doc))
        self.assertEqual(doc["program"], "civil3d")
        self.assertEqual(doc["schema"], "instinct.scene/1")
        self.assertEqual(doc["counts"]["unparsed"], len(doc["unparsed"]))

    def test_registry_dispatches_xml_to_civil3d(self):
        doc = readers.read(PIPES)
        self.assertEqual(doc["program"], "civil3d")


if __name__ == "__main__":
    unittest.main(verbosity=2)
