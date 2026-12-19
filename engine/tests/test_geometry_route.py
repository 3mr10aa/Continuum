"""GET /v1/geometry: the Core page's one read, and the refusals that name a reason.

The route exists so a drawing becomes a model on the machine it sits on, through the
Autodesk program's own reader. Two things are asserted here that a shape test would miss:
the model is the program's own output (same schema, same verify), and every format this
build cannot read is refused by name rather than answered with an empty model.
"""
import json, os, sys, tempfile, unittest
import http.client
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.core_geometry import GeometryRefused, read_drawing
from continuum_mcp.security import RunLog, PermissionGate
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.orchestration import Panel
from continuum_mcp.http_api import ApiApp, ApiServer

SAMPLE = ROOT / "continuum_mcp" / "programs" / "autodesk" / "examples" / "sample_plan.dxf"
PROVIDERS = ROOT / "continuum_mcp" / "data" / "providers.json"


class FakeCaller:
    def call(self, **_kw):
        return {"provider": "p", "model": "m", "status": 200, "text": "x", "usage": {}}


class FakeClarifier:
    def check(self, operation, facts):
        return []


class ReadTests(unittest.TestCase):
    def test_sample_plan_becomes_the_programs_own_model(self):
        out = read_drawing(str(SAMPLE))
        self.assertTrue(out["ok"])
        self.assertEqual(out["schema"], "canonical-bim/1")
        self.assertEqual(out["units"], "mm")
        self.assertEqual(out["counts"]["walls"], 5)
        self.assertEqual(out["counts"]["columns"], 4)
        self.assertGreaterEqual(out["counts"]["openings"], 1)
        # The verify is the program's, not this route's: its own counts and its own issues.
        self.assertEqual(out["verify"]["errors"], 0)
        self.assertTrue(out["verify"]["ok"])
        self.assertIn("issues", out["verify"])
        self.assertIn("disclaimer", out["verify"])
        # The model carries what the page draws.
        for key in ("levels", "walls", "openings", "columns"):
            self.assertIn(key, out["model"])

    def test_a_missing_file_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("/no/such/drawing.dxf")
        self.assertEqual(caught.exception.code, "not_found")

    def test_no_path_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("")
        self.assertEqual(caught.exception.code, "no_path")

    def test_a_dwg_is_converted_here_and_only_a_missing_converter_surfaces(self):
        """A DWG is no longer refused with "save it as DXF": the app converts it itself.

        What this can assert on a machine with no converter is the refusal that is genuinely
        allowed to surface - dwg2dxf absent - and that it names the converter rather than
        asking the person to do the work.
        """
        import shutil
        if shutil.which("dwg2dxf") or os.environ.get("DWG2DXF"):
            self.skipTest("a DWG converter is installed here; this case is the absent one")
        with tempfile.NamedTemporaryFile(suffix=".dwg") as f:
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(f.name)
        self.assertEqual(caught.exception.code, "dwg_no_converter")
        self.assertIn("dwg2dxf", caught.exception.message)
        self.assertNotIn("Save it as DXF", caught.exception.message)

    def test_ifc_is_refused_with_its_own_reason(self):
        with tempfile.NamedTemporaryFile(suffix=".ifc") as f:
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(f.name)
        self.assertEqual(caught.exception.code, "ifc_needs_cloud")
        self.assertIn("Model Derivative", caught.exception.message)

    def test_an_unknown_suffix_names_what_arrived(self):
        with tempfile.NamedTemporaryFile(suffix=".xyz") as f:
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(f.name)
        self.assertEqual(caught.exception.code, "unsupported_format")
        self.assertIn(".xyz", caught.exception.message)

    def test_a_dxf_with_nothing_recognisable_names_its_layers(self):
        with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as f:
            f.write("0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\nX-NOTES\n10\n0\n20\n0\n40\n5\n0\nENDSEC\n0\nEOF\n")
            name = f.name
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing(name)
        self.assertEqual(caught.exception.code, "no_elements")
        self.assertIn("X-NOTES", caught.exception.message)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        log = RunLog(root / "runlog")
        gate = PermissionGate(root / "grants.json", runlog=log)
        keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        caller = FakeCaller()
        panel = Panel(caller, log, root / "runs", gate)
        app = ApiApp(providers_path=PROVIDERS, key_store=keys, run_log=log, permissions=gate,
                     panel=panel, model_caller=caller, clarifier=FakeClarifier())
        self.server = ApiServer(app, session_path=root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=20)
        conn.request("GET", path, headers={"Authorization": f"Bearer {self.info['token']}"})
        r = conn.getresponse()
        body = json.loads(r.read().decode() or "{}")
        conn.close()
        return r.status, body

    def test_a_path_with_a_space_arrives_whole(self):
        # The shell encodes every byte but an unreserved one, so a path with a space in
        # it arrives as one value. A raw space would cut the query, and the engine would
        # be asked about a path nobody named - the failure would look like a missing file.
        import shutil
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "ground floor plan.dxf"
            shutil.copyfile(SAMPLE, copy)
            esc = "".join(
                ch if (ch.isalnum() or ch in "-_.~")
                else "".join(f"%{b:02X}" for b in ch.encode())
                for ch in str(copy)
            )
            status, body = self.get("/v1/geometry?path=" + esc)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["name"], "ground floor plan")
        self.assertGreater(body["counts"]["walls"], 0)

    def test_the_route_answers_with_the_model(self):
        status, body = self.get("/v1/geometry?path=" + str(SAMPLE).replace("/", "%2F"))
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["counts"]["walls"], 5)

    def test_the_route_carries_the_refusal(self):
        status, body = self.get("/v1/geometry?path=%2Fno%2Fsuch%2Fplan.dxf")
        self.assertEqual(status, 422)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "not_found")
        self.assertIn("no file at", body["error"]["message"])

    def test_the_route_still_needs_the_token(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("GET", "/v1/geometry?path=x")
        r = conn.getresponse()
        self.assertEqual(r.status, 401)
        conn.close()


if __name__ == "__main__":
    unittest.main()
