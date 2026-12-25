import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["AUTODESK_MCP_HOME"] = tempfile.mkdtemp()

from autodesk_mcp import model as M, server  # noqa: E402
from autodesk_mcp.adapters import resolve_engine  # noqa: E402
from autodesk_mcp.aps import APS, FakeTransport  # noqa: E402


def room(w=5000, h=4000, t=200, layer="A-WALL"):
    """Rectangular room drawn as outer + inner closed polylines (typical DWG)."""
    outer = [[0, 0], [w, 0], [w, h], [0, h]]
    inner = [[t, t], [w - t, t], [w - t, h - t], [t, h - t]]
    return [{"type": "LWPOLYLINE", "layer": layer, "closed": True, "pts": outer},
            {"type": "LWPOLYLINE", "layer": layer, "closed": True, "pts": inner},
            {"type": "INSERT", "layer": "A-DOOR", "name": "DOOR_900", "pts": [[2500, 100]]},
            {"type": "INSERT", "layer": "A-GLAZ", "name": "WIN-1200", "pts": [[2500, 3900]]},
            {"type": "LWPOLYLINE", "layer": "S-COLS", "closed": True,
             "pts": [[1000, 1000], [1300, 1000], [1300, 1300], [1000, 1300]]},
            {"type": "LINE", "layer": "DIM", "pts": [[0, -500], [5000, -500]]}]


class TestModel(unittest.TestCase):
    def test_recognize_room(self):
        m = M.recognize(room())
        self.assertEqual(len(m["walls"]), 4)
        self.assertTrue(all(abs(w["thickness"] - 200) < 1e-6 for w in m["walls"]))
        self.assertEqual({o["kind"] for o in m["openings"]}, {"door", "window"})
        self.assertTrue(all(o["host"] for o in m["openings"]))
        self.assertEqual(len(m["columns"]), 1)
        v = M.verify(m)
        self.assertTrue(v["ok"], v["issues"])
        q = M.quantities(m)
        self.assertEqual(q["doors"], 1)
        self.assertAlmostEqual(q["columns"]["concrete_m3"], 0.27, places=3)

    def test_verify_catches_errors(self):
        m = M.recognize(room())
        m["walls"].append(dict(m["walls"][0], id="Wdup"))
        m["openings"].append({"id": "Ox", "kind": "door", "host": m["walls"][0]["id"],
                              "offset": 0, "width": 900, "height": 2100, "sill": 0})
        m["openings"].append({"id": "Oy", "kind": "window", "host": "nope",
                              "offset": 0, "width": 900, "height": 1200, "sill": 900})
        codes = {i["code"] for i in M.verify(m)["issues"]}
        self.assertTrue({"WALL_OVERLAP", "OPENING_OUTSIDE", "OPENING_NO_HOST"} <= codes, codes)

    def test_compare(self):
        m = M.recognize(room())
        self.assertTrue(M.compare(m, m)["match"])
        self.assertFalse(M.compare(m, {**m, "walls": m["walls"][:2]})["match"])


class TestEngines(unittest.TestCase):
    live = ["Autodesk.AutoCAD+25_1", "Autodesk.AutoCAD+24_3", "Autodesk.Revit+2026", "Autodesk.Revit+2025"]

    def test_resolve(self):
        self.assertEqual(resolve_engine("autocad", 2026, self.live), "Autodesk.AutoCAD+25_1")
        self.assertEqual(resolve_engine("revit", 2025, self.live), "Autodesk.Revit+2025")
        self.assertEqual(resolve_engine("revit", None, self.live), "Autodesk.Revit+2026")
        with self.assertRaises(ValueError):
            resolve_engine("civil3d", 2026, self.live)
        with self.assertRaises(ValueError):
            resolve_engine("revit", 2019, self.live)


class TestPipelineDryRun(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTransport()
        expected = M.recognize(room())
        self.fake.workitem_outputs = {
            "JxExtractEntities": {"entities": json.dumps({"insunits": 4, "entities": room()}).encode()},
            "CanonicalToRevit": {"result": b"RVT-BYTES", "readback": json.dumps(expected).encode(),
                                 "report": b'{"failures":[]}'}}
        server._aps = APS(self.fake)

    def test_full_loop(self):
        d = tempfile.mkdtemp()
        dwg = Path(d, "plan.dwg"); dwg.write_bytes(b"DWG")
        # The height is declared here because this test is about the pipeline, not about the
        # drawing: a plan carries no storey height, so a body needs one named by the caller.
        r = server.mcp.call_tool("pipeline_dwg_to_revit", {"dwg_path": str(dwg), "autocad_year": 2026,
                                                           "revit_year": 2026, "out_dir": d,
                                                           "wall_height": 3000.0})
        self.assertFalse(r["isError"], r["content"][0]["text"])
        res = r["structuredContent"]
        self.assertEqual(res["status"], "draft_ready_for_engineer_review")
        self.assertTrue(res["roundtrip"]["match"])
        self.assertEqual(Path(res["rvt"]).read_bytes(), b"RVT-BYTES")
        j = server.mcp.call_tool("run_journal", {"run": res["run"]})["structuredContent"]
        self.assertIn("model.json", j["files"])
        acts = [u for m, u in self.fake.calls if m == "POST" and u.endswith("/activities")]
        self.assertEqual(len(acts), 2)

    def test_blocked_when_no_walls_found(self):
        self.fake.workitem_outputs["JxExtractEntities"]["entities"] = json.dumps(
            {"insunits": 4, "entities": [{"type": "LINE", "layer": "X", "pts": [[0, 0], [10, 0]]}]}).encode()
        d = tempfile.mkdtemp(); dwg = Path(d, "x.dwg"); dwg.write_bytes(b"D")
        res = server.mcp.call_tool("pipeline_dwg_to_revit", {"dwg_path": str(dwg)})["structuredContent"]
        self.assertEqual(res["status"], "needs_input")

    def test_lessons(self):
        server.mcp.call_tool("lessons_record", {"topic": "revit:wall", "problem": "wall type missing",
                                                "fix": "duplicate basic wall", "verified": True,
                                                "product": "revit"})
        got = server.mcp.call_tool("lessons_query", {"text": "wall type"})["structuredContent"]
        self.assertTrue(got["lessons"] and got["lessons"][0]["verified"])


class TestStdio(unittest.TestCase):
    def test_protocol(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "engines", "arguments": {"product": "revit", "year": 2026}}},
                {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
        env = {**os.environ, "APS_DRY_RUN": "1", "PYTHONIOENCODING": "utf-8"}
        # The program's own entry point is the compatibility package at the application's root
        # (`autodesk_mcp`), so the subprocess runs there, not in the program's folder.
        tree = ROOT.parents[2]
        p = subprocess.run([sys.executable, "-m", "autodesk_mcp"], cwd=tree, env=env, capture_output=True,
                           text=True, encoding="utf-8", input="\n".join(json.dumps(m) for m in msgs) + "\n", timeout=60)
        out = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4], p.stderr)
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(out[1]["result"]["tools"]), len(server.mcp.tools))
        for t in out[1]["result"]["tools"]:
            self.assertIn(t["name"], out[0]["result"]["instructions"])
        self.assertIn("Autodesk.Revit+2026", out[2]["result"]["content"][0]["text"])
        self.assertEqual(out[3]["error"]["code"], -32601)


class TestGuards(unittest.TestCase):
    """Guards against drift between code, instructions and docs."""

    def test_instructions_list_every_tool(self):
        text = server.mcp.instructions()
        missing = [n for n in server.mcp.tools if n not in text]
        self.assertEqual(missing, [])
        self.assertIn(f"Tools ({len(server.mcp.tools)})", text)

    def test_every_tool_grouped_and_documented(self):
        self.assertEqual([t.name for t in server.mcp.tools.values() if t.group == "misc"], [])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual([n for n in server.mcp.tools if f"`{n}`" not in readme], [])

    def test_runbook_paths_exist(self):
        import re
        rb = (ROOT / "RUNBOOK.md").read_text(encoding="utf-8")
        paths = set(re.findall(r"`((?:examples|scripts|tests|desktop_bridge|revit_appbundle|tools)/[^`\s]+)`", rb))
        self.assertTrue(paths)
        self.assertEqual(sorted(p for p in paths if not (ROOT / p).exists()), [])

    def test_bridge_status_backed_by_evidence(self):
        """Docs may only stop saying UNVERIFIED once a passing evidence file exists."""
        ev = list((ROOT / "examples" / "bridge_evidence").glob("*.json")) if (ROOT / "examples" / "bridge_evidence").exists() else []
        passed = any(json.loads(f.read_text(encoding="utf-8")).get("all_passed") for f in ev)
        rb = (ROOT / "RUNBOOK.md").read_text(encoding="utf-8")
        src = (ROOT / "desktop_bridge" / "AgbimBridge.cs").read_text(encoding="utf-8")
        if not passed:
            self.assertIn("UNVERIFIED", rb)
            self.assertIn("UNVERIFIED", src)
            self.assertNotRegex(rb, r"desktop_bridge.*\| ✅")

    def test_docs_match_behaviour(self):
        """Token is mandatory and save is confined — no doc line may say otherwise."""
        for f in ("RUNBOOK.md", "README.md", "tools/local.py", "desktop_bridge/AgbimBridge.cs"):
            t = (ROOT / f).read_text(encoding="utf-8").lower()
            self.assertNotRegex(t, r"token[^\n]{0,40}\(optional\)|optional auth|توكن[^\n]{0,20}اختياري", f)
        self.assertIn("name", server.mcp.tools["local_saveas"].schema["required"])
        self.assertNotIn("path", server.mcp.tools["local_saveas"].schema["properties"])

    def test_schemas_valid(self):
        for t in server.mcp.tools.values():
            self.assertEqual(t.schema["type"], "object")
            for r in t.schema["required"]:
                self.assertIn(r, t.schema["properties"], t.name)


class TestDxf(unittest.TestCase):
    def test_sample_roundtrip(self):
        out = Path(tempfile.mkdtemp(), "o.dxf")
        r = server.mcp.call_tool("pipeline_dxf_roundtrip",
                                 {"dxf_path": str(ROOT / "examples/sample_plan.dxf"), "out_dxf": str(out),
                                  "wall_height": 3000.0})
        res = r["structuredContent"]
        self.assertEqual(res["summary"], {"walls": 5, "openings": 4, "columns": 4})
        self.assertTrue(res["roundtrip"]["match"] and res["verify"]["ok"])

    def test_model_to_dxf_verifies_after_write(self):
        out = Path(tempfile.mkdtemp(), "m.dxf")
        r = server.mcp.call_tool("model_to_dxf", {"model": M.recognize(room()), "dxf_path": str(out)})
        res = r["structuredContent"]
        self.assertTrue(res["ok"] and res["bytes"] > 0 and out.exists())
        self.assertTrue(server.mcp.call_tool("model_to_dxf", {"model": M.recognize(room()),
                                                               "dxf_path": str(out) + ".dwg"})["isError"])

    def test_units_and_arabic_layers(self):
        p = Path(tempfile.mkdtemp(), "m.dxf")
        p.write_text("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n6\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
                     "0\nLINE\n8\nحوائط\n10\n0\n20\n0\n11\n5\n21\n0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
        r = server.mcp.call_tool("dxf_extract", {"dxf_path": str(p), "include_entities": True})["structuredContent"]
        self.assertEqual(r["entities"][0]["pts"], [[0, 0], [5000, 0]])
        self.assertEqual(r["layers"], ["حوائط"])


class TestLocalBridge(unittest.TestCase):
    """Fake AgbimBridge over real HTTP (exercises the client exactly as against AutoCAD)."""

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        ents = {"insunits": 6, "entities": [{"type": "LINE", "layer": "A-WALL", "pts": [[0, 0], [4, 0]]}]}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                if self.headers.get("X-Agbim-Token") != "s3cret":
                    code, res = 401, {"error": "bad token"}
                elif self.path == "/status":
                    code, res = 200, {"product": "AutoCAD", "acad": "25.1"}
                elif self.path == "/extract":
                    code, res = 200, ents
                elif self.path == "/draw":
                    n = 2 * len(body["model"]["walls"]) + len(body["model"]["columns"])
                    code, res = 200, {"attempted": n, "verified_in_db": n, "ok": True}
                elif self.path == "/saveas":
                    code, res = 200, {"path": "C:/AgbimOutput/" + body["name"], "bytes": 1234,
                                      "entities_source": 10, "entities_readback": 10,
                                      "original_association_kept": True, "ok": body["name"] != "bad.dwg"}
                else:
                    code, res = 500, {"error": "Civil 3D API not loaded: this is plain AutoCAD"}
                b = json.dumps(res).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass

        cls.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["AGBIM_BRIDGE_URL"] = f"http://127.0.0.1:{cls.srv.server_port}"
        os.environ["AGBIM_BRIDGE_TOKEN"] = "s3cret"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, name, args=None):
        return server.mcp.call_tool(name, args or {})

    def test_status_extract_draw(self):
        self.assertEqual(self.call("local_status")["structuredContent"]["product"], "AutoCAD")
        ex = self.call("local_extract", {"include_entities": True})["structuredContent"]
        self.assertEqual(ex["entities"][0]["pts"][1], [4000.0, 0])
        d = self.call("local_draw_model", {"model": M.recognize(room())})["structuredContent"]
        self.assertEqual(d["verified_in_db"], 9)

    def test_saveas_guarded_verified_and_audited(self):
        for bad in ("../x.dwg", "C:/Windows/x.dwg", "sub/x.dwg", "x.txt", ""):
            r = self.call("local_saveas", {"name": bad})
            self.assertTrue(r["isError"], bad)
        ok = self.call("local_saveas", {"name": "plan_v2.dwg"})
        self.assertFalse(ok["isError"]); self.assertTrue(ok["structuredContent"]["original_association_kept"])
        self.assertTrue(self.call("local_saveas", {"name": "bad.dwg"})["isError"])  # unverified => error
        log = [json.loads(l) for l in (Path(os.environ["AUTODESK_MCP_HOME"]) / "audit.jsonl").read_text(
            encoding="utf-8").splitlines() if '"local_saveas"' in l]
        outcomes = [(l["args"].get("name"), l["outcome"]) for l in log]
        self.assertIn(("plan_v2.dwg", "ok"), outcomes)
        self.assertIn(("../x.dwg", "error"), outcomes)
        self.assertIn(("bad.dwg", "error"), outcomes)

    def test_token_mandatory_and_file_fallback(self):
        tok = os.environ.pop("AGBIM_BRIDGE_TOKEN")
        old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
        try:
            r = self.call("local_status")
            self.assertTrue(r["isError"]); self.assertIn("no bridge token", r["content"][0]["text"])
            f = Path(os.environ["LOCALAPPDATA"], "Agbim", "bridge.token")
            f.parent.mkdir(parents=True); f.write_text(tok, encoding="utf-8")
            self.assertFalse(self.call("local_status")["isError"])
        finally:
            os.environ["AGBIM_BRIDGE_TOKEN"] = tok
            if old is None:
                os.environ.pop("LOCALAPPDATA")
            else:
                os.environ["LOCALAPPDATA"] = old

    def test_civil_on_plain_autocad_is_clear_error(self):
        r = self.call("civil_alignments")
        self.assertTrue(r["isError"])
        self.assertIn("plain AutoCAD", r["content"][0]["text"])

    def test_unreachable(self):
        old = os.environ["AGBIM_BRIDGE_URL"]
        os.environ["AGBIM_BRIDGE_URL"] = "http://127.0.0.1:1"
        try:
            r = self.call("local_status")
            self.assertTrue(r["isError"]); self.assertIn("RUNBOOK", r["content"][0]["text"])
        finally:
            os.environ["AGBIM_BRIDGE_URL"] = old


if __name__ == "__main__":
    unittest.main()
