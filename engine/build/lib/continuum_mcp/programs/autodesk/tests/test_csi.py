import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["AUTODESK_MCP_HOME"] = tempfile.mkdtemp()

from autodesk_mcp import csi, server  # noqa: E402

TOOLS = set(server.mcp.tools)
FIXTURE = (ROOT / "tests" / "fixtures" / "csi_parser_fixture.txt").read_text(encoding="utf-8")


def call(name, args=None):
    r = server.mcp.call_tool(name, args or {})
    return r["isError"], r.get("structuredContent", r["content"][0]["text"])


class TestShippedData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree, cls.tmap = csi.load_tree(), csi.load_map()

    def test_fifty_slots_each_with_status_and_source(self):
        self.assertEqual([d["number"] for d in self.tree["divisions"]], [f"{i:02d}" for i in range(50)])
        for d in self.tree["divisions"]:
            self.assertIn(d["status"], csi.DIVISION_STATUS, d["number"])
            self.assertTrue(d["sources"] and all(s in self.tree["sources"] for s in d["sources"]), d["number"])

    def test_no_empty_place_in_divisions(self):
        for d in self.tree["divisions"]:
            if d["status"] == "reserved":
                self.assertIsNone(d["title"], d["number"])
            else:
                self.assertTrue(d["title"].strip(), d["number"])

    def test_source_conflicts_are_recorded_not_resolved_silently(self):
        by = {d["number"]: d for d in self.tree["divisions"]}
        for n in ("15", "16", "20"):
            self.assertEqual(by[n]["status"], "disputed", n)
            self.assertIn("S1", by[n]["conflict"]); self.assertTrue(by[n]["note"])
        for n in ("23", "35", "43", "44"):
            self.assertEqual(by[n]["confidence"], "sources_differ_on_wording", n)
            self.assertNotEqual(by[n]["title_variants"]["S1"], by[n]["title_variants"]["S2"])

    def test_shipped_data_is_internally_valid(self):
        self.assertEqual(csi.validate(self.tree, self.tmap, TOOLS), [])

    def test_counts_recounted_from_file(self):
        c = csi.coverage(self.tree)
        self.assertEqual(c["division_slots"], 50)
        self.assertEqual(c["divisions_by_status"], {"disputed": 3, "reserved": 12, "titled": 35})
        self.assertEqual(c["non_reserved_divisions"], 38)
        self.assertEqual(sum(c["divisions_by_status"].values()), c["division_slots"])
        self.assertEqual(c["sections_loaded"], len(self.tree["sections"]))

    def test_map_has_entry_for_every_live_division_and_none_has_reason(self):
        live = {d["number"] for d in self.tree["divisions"] if d["status"] != "reserved"}
        self.assertEqual(set(self.tmap["divisions"]), live)
        for n, m in self.tmap["divisions"].items():
            self.assertIn(m["coverage"], csi.COVERAGE)
            self.assertTrue(m["gap_reason"].strip(), n)
            if m["coverage"] == "none":
                self.assertEqual(m["tools"], [], n)
            else:
                self.assertTrue(any(t in m["evidence"] for t in m["tools"]), f"{n}: evidence names none of its tools")

    def test_map_tools_exist_in_registry(self):
        for n, m in self.tmap["divisions"].items():
            self.assertTrue(set(m["tools"]) <= TOOLS, n)
        self.assertTrue(set(self.tmap["cross_cutting_tools"]["tools"]) <= TOOLS)

    def test_verify_says_incomplete_with_reasons(self):
        v = csi.verify(self.tree, self.tmap, TOOLS)
        self.assertEqual(v["status"], "incomplete")
        self.assertTrue(any("official" in r for r in v["reasons"]))
        self.assertTrue(any("38 of 38" in r for r in v["reasons"]))

    def test_sections_not_loaded_is_declared_in_data(self):
        self.assertEqual(self.tree["sections"], [])
        self.assertFalse(self.tree["sections_status"]["loaded"])
        self.assertTrue(self.tree["sections_status"]["reason"].strip())


class TestValidatorRejectsDefects(unittest.TestCase):
    """The validator must fail on every kind of empty or unsourced place; a validator that passes these is the bug."""

    def setUp(self):
        self.t, self.m = csi.load_tree(), csi.load_map()

    def problems(self):
        return csi.validate(self.t, self.m, TOOLS)

    def test_empty_title(self):
        self.t["divisions"][3]["title"] = " "
        self.assertTrue(any("division 03" in p for p in self.problems()))

    def test_unsourced_division(self):
        self.t["divisions"][4]["sources"] = []
        self.assertTrue(any("division 04" in p for p in self.problems()))

    def test_missing_division_slot(self):
        del self.t["divisions"][7]
        self.assertTrue(any("00..49" in p for p in self.problems()))

    def test_missing_map_entry(self):
        del self.m["divisions"]["05"]
        self.assertTrue(any("division 05 has no entry" in p for p in self.problems()))

    def test_none_without_reason(self):
        self.m["divisions"]["05"]["gap_reason"] = ""
        self.assertTrue(any("tool map 05" in p for p in self.problems()))

    def test_partial_without_evidence(self):
        self.m["divisions"]["03"]["evidence"] = ""
        self.assertTrue(any("tool map 03" in p for p in self.problems()))

    def test_unknown_tool(self):
        self.m["divisions"]["03"]["tools"] = ["no_such_tool"]
        self.assertTrue(any("unknown tool" in p for p in self.problems()))

    def test_bad_sections(self):
        good = {"number": "03 30 00", "title": "x", "level": 2, "level_basis": "pattern", "source": "S1"}
        self.t["sections"] = [good, dict(good), dict(good, number="17 10 00"), dict(good, number="04 10 00", title=""),
                              dict(good, number="05 10 00", source="S9"), dict(good, number="06 10 00", level=None)]
        text = "\n".join(self.problems())
        for needle in ("duplicate", "reserved/unknown", "empty title", "not in sources", "bad level"):
            self.assertIn(needle, text)

    def test_sections_without_official_source_never_complete(self):
        self.t["sections"] = [{"number": f"{d['number']} 10 00", "title": "t", "level": 2, "level_basis": "pattern",
                               "source": "S1"} for d in self.t["divisions"] if d["status"] != "reserved"]
        v = csi.verify(self.t, self.m, TOOLS)
        self.assertEqual(v["status"], "incomplete")
        self.assertTrue(any("official" in r for r in v["reasons"]))


class TestParserAndImport(unittest.TestCase):
    def test_normalize(self):
        for raw in ("03 30 00", "033000", "03.30.00", " 03 30 00 "):
            self.assertEqual(csi.normalize(raw), "03 30 00")
        self.assertEqual(csi.normalize("03 30 00.13"), "03 30 00.13")
        for bad in ("3 30 00", "03 30", "abc", "03 30 0"):
            self.assertIsNone(csi.normalize(bad))

    def test_levels_by_pattern(self):
        self.assertEqual([csi.level_by_pattern(n) for n in ("03 00 00", "03 10 00", "03 11 00", "03 11 13", "03 11 13.13")],
                         [1, 2, 3, 4, 5])

    def test_parse_fixture(self):
        r = csi.parse_list(FIXTURE)
        e = r["entries"]
        self.assertEqual(len(e), 10)
        self.assertEqual(e["03 30 00"]["title"], "Synthetic Title F")
        self.assertEqual(e["03 05 00"]["title"], "Synthetic Title E")
        self.assertTrue(all(x["level_basis"] == "pattern" for x in e.values()))
        self.assertEqual([c["number"] for c in r["conflicts"]], ["04 10 00"])
        self.assertEqual(e["04 10 00"]["title"], "Synthetic Title G")        # first title kept, conflict reported
        self.assertEqual(r["division_headers"], {"03": "Concrete"})
        self.assertEqual(len(r["unparsed"]), 2)                               # the fixture banner and the page line

    def test_csv_takes_level_from_file(self):
        r = csi.parse_list("number,title,level\n03 30 00,Synthetic,2\n03 31 00,Synthetic2,\n", "csv")
        self.assertEqual(r["entries"]["03 30 00"]["level_basis"], "source")
        self.assertEqual(r["entries"]["03 31 00"]["level_basis"], "pattern")
        self.assertEqual(r["unparsed"], [])

    def test_import_fixture(self):
        tree = csi.load_tree()
        new, rep = csi.import_into(tree, FIXTURE, fmt="text", source_name="fixture.txt", edition="fixture")
        self.assertEqual(tree["sections"], [])                                 # input not mutated
        self.assertEqual(rep["rejected_division_reserved_or_unknown"], ["17 10 00"])
        self.assertEqual(rep["sections_added_or_updated"], 7)
        self.assertEqual(rep["divisions_updated_from_file"], ["03", "04"])     # 03: confidence upgraded; 04: renamed
        d3 = next(d for d in new["divisions"] if d["number"] == "03")
        self.assertEqual((d3["title"], d3["confidence"]), ("Concrete", "official_file_confirms"))
        d4 = next(d for d in new["divisions"] if d["number"] == "04")
        self.assertEqual(d4["title"], "Masonry Renamed By Official File")
        self.assertEqual(d4["history"][0]["title"], "Masonry")
        self.assertIn("04", rep["divisions_whose_title_matched_no_known_title"])
        src = new["sources"][rep["source_id"]]
        self.assertEqual(src["kind"], "official_file"); self.assertEqual(len(src["sha256"]), 64)
        self.assertEqual(csi.validate(new, csi.load_map(), TOOLS), [])
        self.assertEqual(csi.verify(new, csi.load_map(), TOOLS)["status"], "incomplete")   # 36 divisions still empty

    def test_import_requires_edition(self):
        with self.assertRaises(ValueError):
            csi.import_into(csi.load_tree(), FIXTURE, fmt="text", source_name="f", edition=" ")

    def test_full_pipeline_reaches_complete_only_with_every_division_and_no_conflicts(self):
        tree, tmap = csi.load_tree(), csi.load_map()
        lines = []
        for d in tree["divisions"]:
            if d["status"] == "reserved":
                continue
            lines.append(f"DIVISION {d['number']} - {d['title']}")
            lines.append(f"{d['number']} 10 00 Synthetic Section {d['number']}")
        new, rep = csi.import_into(tree, "\n".join(lines), fmt="text", source_name="synthetic_all.txt", edition="synthetic")
        v = csi.verify(new, tmap, TOOLS)
        self.assertEqual(v["problems"], [])
        self.assertEqual(v["status"], "complete_relative_to_source", v["reasons"])
        self.assertEqual(csi.coverage(new)["sections_loaded"], 38)
        # drop one division's section -> must fall back to incomplete and name the count
        new["sections"] = [s for s in new["sections"] if not s["number"].startswith("48")]
        v2 = csi.verify(new, tmap, TOOLS)
        self.assertEqual(v2["status"], "incomplete"); self.assertTrue(any("1 of 38" in r for r in v2["reasons"]))

    def test_cli_dry_run_and_bad_file(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import csi_import
        f = Path(tempfile.mkdtemp(), "list.txt"); f.write_text("nothing parseable here\n", encoding="utf-8")
        before = csi.TREE_FILE.read_bytes()
        self.assertEqual(csi_import.main([str(f), "--edition", "x"]), 1)       # zero sections -> exit 1, nothing written
        self.assertEqual(csi.TREE_FILE.read_bytes(), before)
        self.assertEqual(csi_import.main([str(ROOT / "tests/fixtures/csi_parser_fixture.txt"), "--edition", "x",
                                          "--dry-run"]), 1)                     # fixture has an in-file title conflict
        self.assertEqual(csi.TREE_FILE.read_bytes(), before)


class TestTools(unittest.TestCase):
    def test_registered_grouped_and_listed(self):
        names = ["csi_tree", "csi_lookup", "csi_map", "csi_gaps", "csi_verify"]
        for n in names:
            self.assertEqual(server.mcp.tools[n].group, "csi")
            self.assertIn(n, server.mcp.instructions())

    def test_tree_tool(self):
        err, r = call("csi_tree")
        self.assertFalse(err); self.assertEqual(len(r["divisions"]), 50)
        self.assertFalse(r["sections_status"]["loaded"]); self.assertTrue(r["sections_status"]["reason"])
        err, r = call("csi_tree", {"division": "3", "depth": 2})
        self.assertEqual(r["divisions"][0]["title"], "Concrete"); self.assertEqual(r["divisions"][0]["sections_loaded"], 0)
        self.assertTrue(call("csi_tree", {"division": "77"})[0])

    def test_lookup_tool(self):
        _, r = call("csi_lookup", {"number": "03 00 00"})
        self.assertTrue(r["found"]); self.assertEqual(r["tool_link"]["coverage"], "partial")
        self.assertIn("model_quantities", r["tool_link"]["tools"])
        _, r = call("csi_lookup", {"number": "033000"})
        self.assertFalse(r["found"]); self.assertIn("not loaded", r["reason"])
        self.assertEqual(r["division_title"], "Concrete")
        _, r = call("csi_lookup", {"number": "17 00 00"})
        self.assertTrue(r["found"] is True and r["tool_link"]["coverage"] == "not_applicable")
        _, r = call("csi_lookup", {"number": "hello"})
        self.assertFalse(r["found"])
        _, r = call("csi_lookup", {"number": "77 10 00"})
        self.assertFalse(r["found"]); self.assertIn("outside", r["reason"])

    def test_map_tool(self):
        _, r = call("csi_map")
        self.assertEqual(r["counts"], {"direct": 0, "none": 31, "not_applicable": 12, "partial": 7})
        self.assertEqual(len(r["rows"]), 50)
        _, r = call("csi_map", {"division": "05"})
        self.assertEqual(r["rows"][0]["coverage"], "none"); self.assertTrue(r["rows"][0]["gap_reason"])

    def test_gaps_tool(self):
        _, r = call("csi_gaps")
        self.assertEqual(len(r["no_tool"]), 31); self.assertEqual(len(r["partial_only"]), 7)
        self.assertFalse(r["size_known"]); self.assertIn("unknown", r["size_note"])
        tiers = [x["tier"] for x in r["no_tool"]]
        self.assertEqual(tiers, sorted(tiers))
        self.assertTrue(all(x["sections_loaded"] is None for x in r["no_tool"]))
        self.assertTrue(all(x["status"] != "reserved" for x in r["no_tool"] + r["partial_only"]))
        self.assertTrue({x["division"] for x in r["no_tool"]}.isdisjoint({x["division"] for x in r["partial_only"]}))

    def test_gaps_rank_by_size_once_sections_exist(self):
        tree, tmap = csi.load_tree(), csi.load_map()
        tree["sections"] = [{"number": f"{n} {i}0 00", "title": "t", "level": 2, "level_basis": "pattern", "source": "S1"}
                            for n, c in (("05", 3), ("06", 1)) for i in range(1, c + 1)]
        g = csi.gaps(tree, tmap)
        self.assertTrue(g["size_known"])
        tier1 = [x["division"] for x in g["no_tool"] if x["tier"] == 1]
        self.assertEqual(tier1[:2], ["05", "06"])                              # bigger loaded division first within tier

    def test_verify_tool(self):
        _, r = call("csi_verify")
        self.assertEqual(r["status"], "incomplete"); self.assertEqual(r["problems"], [])


if __name__ == "__main__":
    unittest.main()
