"""Tests for the Maya ASCII reader.

Two kinds of test:

* the reader's own claims, checked against a real scene file;
* an independent cross-check: node, connection and dynamic-attribute counts
  are recomputed from the raw text with line-anchored regexes, a second
  implementation that shares no code with the parser.  If the two disagree,
  the reader is wrong.

Run:  python3 -m unittest discover -s tests -v
"""

import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import readers                     # noqa: E402
from readers import canonical, maya_ma   # noqa: E402

SAMPLES = os.path.join(ROOT, "samples")
CUBE = os.path.join(SAMPLES, "cube.ma")          # Maya 2017, small
TABLE = os.path.join(SAMPLES, "Table.ma")        # Maya 2015, 146 KB
INSTANCER = os.path.join(SAMPLES, "InstancerDrawTest.ma")


def raw_counts(path):
    """Independent count straight off the text, no parser involved."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    return {
        "createNode": len(re.findall(r"(?m)^createNode\s", text)),
        "setAttr": len(re.findall(r"(?m)^[ \t]*setAttr\s", text)),
        "addAttr": len(re.findall(r"(?m)^[ \t]*addAttr\s", text)),
        "connectAttr": len(re.findall(r"(?m)^[ \t]*connectAttr\s", text)),
    }


class RealScene(unittest.TestCase):
    def setUp(self):
        self.doc = maya_ma.read(CUBE)
        self.nodes = {n["name"]: n for n in self.doc["data"]["nodes"]}

    def test_header_and_version(self):
        self.assertTrue(self.doc["file"]["header"].startswith("//Maya ASCII"))
        self.assertEqual(self.doc["program"], "maya")
        self.assertEqual(self.doc["language"], "python")
        self.assertEqual(self.doc["program_version"], "Maya 2017")

    def test_units_and_requirements(self):
        self.assertEqual(self.doc["data"]["units"]["l"], "centimeter")
        self.assertEqual(self.doc["data"]["units"]["a"], "degree")
        mods = [r["module"] for r in self.doc["data"]["requirements"]]
        self.assertIn("maya", mods)
        self.assertIn("stereoCamera", mods)

    def test_node_types_and_parenting(self):
        self.assertEqual(self.nodes["persp"]["type"], "transform")
        self.assertEqual(self.nodes["perspShape"]["type"], "camera")
        self.assertEqual(self.nodes["perspShape"]["parent"], "persp")
        self.assertIn("persp", self.doc["data"]["dag"]["roots"])
        self.assertIn("perspShape", self.doc["data"]["dag"]["children"]["persp"])

    def test_attribute_values_are_typed(self):
        t = self.nodes["persp"]["attrs"][".t"]
        self.assertEqual(t["type"], "double3")
        self.assertEqual(t["values"], [28.0, 21.0, 28.0])
        vis = self.nodes["persp"]["attrs"][".v"]
        self.assertIs(vis["values"][0], False)          # MEL "no"
        keyable = self.nodes["perspShape"]["attrs"][".v"]
        self.assertEqual(keyable["flags"].get("k"), False)   # setAttr -k off

    def test_connections_resolve_or_are_named_as_dangling(self):
        conns = self.doc["data"]["connections"]
        self.assertEqual(len(conns), 4)
        names = set(self.nodes)
        dangling = {d["node"] for d in self.doc["data"]["dangling_connection_ends"]}
        for c in conns:
            for side in ("source", "destination"):
                node = c[side].split(".")[0]
                self.assertTrue(node in names or node in dangling, c)
        # both are Maya startup nodes that a .ma never writes out: the file
        # names them, a file-only reader cannot see them, so they are reported
        self.assertEqual(dangling, {":defaultRenderingList1", ":initialShadingGroup"})
        self.assertEqual(self.doc["counts"]["dangling_connection_ends"], 2)

    def test_nothing_unparsed_in_a_real_scene(self):
        self.assertEqual(self.doc["unparsed"], [])
        self.assertEqual(self.doc["counts"]["unparsed"], 0)


class IndependentCrossCheck(unittest.TestCase):
    """The parser against a second implementation: line-anchored regex counts."""

    def _check(self, path):
        doc = maya_ma.read(path)
        raw = raw_counts(path)
        c = doc["counts"]
        self.assertEqual(c["nodes"], raw["createNode"], "nodes vs createNode lines")
        self.assertEqual(c["connections"], raw["connectAttr"], "connections")
        self.assertEqual(c["dynamic_attributes"], raw["addAttr"], "dynamic attrs")
        self.assertEqual(c["attributes"] + c["attribute_overrides"], raw["setAttr"],
                         "attributes + re-set vs setAttr lines")
        return doc, raw

    def test_cube(self):
        doc, raw = self._check(CUBE)
        self.assertEqual(raw["createNode"], 19)

    def test_table_146kb(self):
        doc, raw = self._check(TABLE)
        self.assertEqual(raw["createNode"], 37)
        self.assertEqual(raw["addAttr"], 369)
        self.assertEqual(doc["unparsed"], [])

    def test_instancer(self):
        self._check(INSTANCER)


class NoCaps(unittest.TestCase):
    def test_every_node_in_the_big_file_is_returned(self):
        doc = maya_ma.read(TABLE)
        names = [n["name"] for n in doc["data"]["nodes"]]
        self.assertEqual(len(names), 37)
        self.assertEqual(len(set(names)), 37)
        # the last node defined in the file is present, not truncated away
        with open(TABLE, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        last = re.findall(r'(?m)^createNode\s+\S+.*?-n\s+"([^"]+)"', text)[-1]
        self.assertIn(last, names)

    def test_all_dynamic_attributes_kept(self):
        doc = maya_ma.read(TABLE)
        total = sum(len(n["dynamic_attrs"]) for n in doc["data"]["nodes"])
        self.assertEqual(total, 369)


class Refusals(unittest.TestCase):
    def test_unknown_command_is_recorded_not_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "odd.ma")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write('//Maya ASCII 2024 scene\n'
                         'requires maya "2024";\n'
                         'createNode transform -n "a";\n'
                         '\tsetAttr ".tx" 5;\n'
                         'someFutureCommand -x 1 "y";\n')
            doc = maya_ma.read(p)
            self.assertEqual(doc["counts"]["nodes"], 1)
            self.assertEqual(len(doc["unparsed"]), 1)
            self.assertEqual(doc["unparsed"][0]["keyword"], "someFutureCommand")
            self.assertEqual(doc["unparsed"][0]["line"], 5)
            self.assertEqual(doc["counts"]["unparsed"], 1)

    def test_semicolon_and_newline_inside_a_string_do_not_split_the_statement(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "str.ma")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write('//Maya ASCII 2024 scene\n'
                         'createNode script -n "uiConfig";\n'
                         '\tsetAttr ".b" -type "string" (\n'
                         '\t\t"if (x) { y(); }\\n// a ; b\\n"\n'
                         '\t\t+ "more ; text\\n");\n')
            doc = maya_ma.read(p)
            self.assertEqual(doc["counts"]["nodes"], 1)
            self.assertEqual(doc["unparsed"], [])
            val = doc["data"]["nodes"][0]["attrs"][".b"]["values"][0]
            self.assertIn(";", val)
            self.assertIn("more ; text", val)
            self.assertEqual(doc["counts"]["statements"], 2)

    def test_binary_scene_is_refused_with_a_reason(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "scene.mb")
            with open(p, "wb") as fh:
                fh.write(b"\x00\x00\x00\x00MAYA")
            with self.assertRaises(maya_ma.MayaAsciiError) as ctx:
                maya_ma.read(p)
            self.assertIn(".mb", str(ctx.exception))

    def test_non_maya_text_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "notes.ma")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("hello, not a scene\n")
            with self.assertRaises(maya_ma.MayaAsciiError):
                maya_ma.read(p)

    def test_program_without_a_reader_says_so(self):
        with self.assertRaises(readers.NoReader) as ctx:
            readers.read("/tmp/model.rvt")
        self.assertIn("maya", str(ctx.exception))


class Contract(unittest.TestCase):
    def test_document_shape(self):
        doc = maya_ma.read(CUBE)
        self.assertTrue(canonical.check(doc))
        self.assertEqual(doc["schema"], "instinct.scene/1")
        for key in ("program", "language", "scene_format", "file", "data",
                    "counts", "unparsed", "warnings"):
            self.assertIn(key, doc)

    def test_registry_dispatches_by_extension(self):
        doc = readers.read(CUBE)
        self.assertEqual(doc["program"], "maya")


if __name__ == "__main__":
    unittest.main(verbosity=2)
