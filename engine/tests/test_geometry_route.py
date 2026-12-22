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
        # Exactly four: "at least one" is the assertion that let a building with no doors and
        # no windows pass, because one is what a model with a single stray opening also says.
        self.assertEqual(out["counts"]["openings"], 4)
        # The verify restates the model's own counts, so a page that shows a count and a
        # verify line cannot show two different numbers for one drawing.
        self.assertTrue(out["verify"]["ok"])
        for key in ("walls", "openings", "columns", "stairs"):
            self.assertEqual(out["verify"][key], out["counts"][key], key)
        self.assertIn("openings_without_host", out["verify"])
        # The model carries what the page draws.
        for key in ("levels", "walls", "openings", "columns"):
            self.assertIn(key, out["model"])

    def test_a_drawing_whose_doors_are_linework_keeps_an_exact_opening_count(self):
        """A door drawn as linework is a door, and the count is exact.

        This is the shape 26-3 arrives in: no door blocks at all, the doors and windows are
        polylines on the door and window layers. The model has to hold them - a building with
        no openings is a building with no doors - and hold the exact number, because
        "at least one" passes on a model that dropped all but one.
        """
        door_layer, wall_layer = "A-DOOR", "A-WALL"
        body = [
            (0, "SECTION"), (2, "ENTITIES"),
            (0, "LINE"), (8, wall_layer), (10, 0), (20, 0), (11, 5000), (21, 0),
            (0, "LINE"), (8, wall_layer), (10, 0), (20, 200), (11, 5000), (21, 200),
            # one door leaf and its swing, both on the door layer
            (0, "LWPOLYLINE"), (8, door_layer), (90, 2), (70, 0),
            (10, 2000), (20, 0), (10, 2900), (20, 0),
            (0, "LWPOLYLINE"), (8, door_layer), (90, 2), (70, 0),
            (10, 2000), (20, 0), (10, 2000), (20, 900),
            (0, "ENDSEC"), (0, "EOF"),
        ]
        text = "".join(f"{code}\n{value}\n" for code, value in body)
        with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as f:
            f.write(text)
            name = f.name
        self.addCleanup(lambda: Path(name).unlink(missing_ok=True))
        out = read_drawing(name)
        self.assertEqual(out["counts"]["walls"], 1)
        self.assertEqual(out["counts"]["openings"], 1)

    @unittest.skipUnless(
        (Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads")) / "26-3.dxf").is_file(),
        "the real linework drawing is not on this machine")
    def test_the_real_linework_drawing_keeps_every_opening(self):
        """26-3 as it arrives: 384 walls, 292 openings, 5 stairs - the exact numbers.

        The openings are unanchored (`host: None`) because the recogniser cannot tie them to a
        wall, and a cleanup that dropped the walls parked far from the plan took all 292 with
        them. This test is what would have caught it: it asserts the number, not that the
        building has "some" doors.
        """
        path = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads")) / "26-3.dxf"
        out = read_drawing(str(path))
        self.assertEqual(out["counts"]["walls"], 384)
        self.assertEqual(out["counts"]["openings"], 292)
        self.assertEqual(out["counts"]["stairs"], 5)

    def test_a_missing_file_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("/no/such/drawing.dxf")
        self.assertEqual(caught.exception.code, "not_found")

    def test_no_path_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("")
        self.assertEqual(caught.exception.code, "no_path")

    def test_a_dwg_without_a_converter_names_the_converter(self):
        # A DWG is read by converting it first. The refusal names the converter, not the
        # drawing: the drawing is not empty, and there is no dwg2dxf to hand it to.
        #
        # "No converter" is made true here rather than assumed. The Windows run puts the
        # payload's dwg2dxf.exe on PATH before this file runs, so on that machine a converter
        # is there and the reader went on to read the file - and the file was still open,
        # which Windows refuses with PermissionError. Two changes: the file is written and
        # closed before it is read, and PATH and DWG2DXF are emptied for the length of the
        # read, so the test says what it means on a machine that has LibreDWG installed.
        import os
        saved = {name: os.environ.get(name) for name in ("DWG2DXF", "PATH")}
        with tempfile.TemporaryDirectory() as d:
            dwg = Path(d) / "plan.dwg"
            dwg.write_bytes(b"AC1032 not a real dwg, nothing here needs to be one")
            os.environ.pop("DWG2DXF", None)
            os.environ["PATH"] = str(Path(d) / "no-converter-here")
            try:
                with self.assertRaises(GeometryRefused) as caught:
                    read_drawing(str(dwg))
            finally:
                for name, value in saved.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
        self.assertEqual(caught.exception.code, "dwg_needs_converter")
        self.assertIn("dwg2dxf", caught.exception.message)
        self.assertIn("DXF", caught.exception.message)

    def test_the_page_names_the_reader_the_tool_names(self):
        # One file, read once, must not answer with two route names. The tool says "libre" for
        # a DWG because LibreDWG read it; the page said "dwg via dwg2dxf" for the same read,
        # and the build's chain asks the page for the route the tool reported.
        from continuum_mcp.core_geometry import _route_of
        self.assertEqual(_route_of("plan.dwg"), "libre")
        self.assertEqual(_route_of("plan.dxf"), "dxf")
        self.assertEqual(_route_of("plan.ifc"), "ifc via IfcOpenShell")

    def _stand_in(self, folder, body):
        """A converter written by the test, launched the way this system launches one.

        The stand-in was a shell script only. Windows cannot run a shell script, so the name
        `dwg2dxf` never resolved to it, a real dwg2dxf.exe on PATH answered instead, and it
        refused the fake DWG - the test went red on the machine, not in the code. The body is
        one Python program; the shim around it is a .bat on Windows and a shell script
        everywhere else, so the same converter is exercised on both.
        """
        import os
        program = Path(folder) / "stand_in_converter.py"
        program.write_text(body)
        if os.name == "nt":
            shim = Path(folder) / "dwg2dxf.bat"
            shim.write_text(f'@echo off\r\n"{sys.executable}" "{program}" %*\r\n')
        else:
            shim = Path(folder) / "dwg2dxf"
            shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{program}" "$@"\n')
            shim.chmod(0o755)
        return shim

    def test_a_dwg_is_read_through_the_converter_when_one_is_named(self):
        # The converter is the only way in, so a named one is exercised end to end: a stand-in
        # that writes a real DXF, and the reader that reads it.
        import os
        with tempfile.TemporaryDirectory() as d:
            script = self._stand_in(d, "import shutil, sys\n"
                                       "args = sys.argv[1:]\n"
                                       "out = args[args.index('-o') + 1] if '-o' in args else args[-1]\n"
                                       f"shutil.copy({str(SAMPLE)!r}, out)\n")
            dwg = Path(d) / "plan.dwg"
            dwg.write_bytes(b"AC1032 not a real dwg, the stand-in does not care")
            saved = os.environ.get("DWG2DXF")
            os.environ["DWG2DXF"] = str(script)
            try:
                out = read_drawing(str(dwg))
            finally:
                if saved is None:
                    os.environ.pop("DWG2DXF", None)
                else:
                    os.environ["DWG2DXF"] = saved
        self.assertTrue(out["ok"])
        self.assertEqual(out["counts"]["walls"], 5)

    def test_a_converter_that_fails_is_a_refusal_not_a_blank_model(self):
        # The positive test above proves the converter path runs. This one proves the test can
        # still go red on it: a converter that exits non-zero and writes nothing must be a
        # refusal that names the converter, never an empty model reported as read.
        import os
        with tempfile.TemporaryDirectory() as d:
            script = self._stand_in(d, "import sys\nsys.exit(3)\n")
            dwg = Path(d) / "plan.dwg"
            dwg.write_bytes(b"AC1032 not a real dwg, the stand-in does not care")
            saved = os.environ.get("DWG2DXF")
            os.environ["DWG2DXF"] = str(script)
            try:
                with self.assertRaises(GeometryRefused) as caught:
                    read_drawing(str(dwg))
            finally:
                if saved is None:
                    os.environ.pop("DWG2DXF", None)
                else:
                    os.environ["DWG2DXF"] = saved
        self.assertEqual(caught.exception.code, "read_failed")
        self.assertIn("dwg2dxf", caught.exception.message)

    def test_ifc_that_cannot_be_parsed_is_named(self):
        # This build reads IFC itself, so a file that is not an IFC is a failed read with the
        # file named - not a refusal to try.
        with tempfile.NamedTemporaryFile(suffix=".ifc") as f:
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(f.name)
        self.assertEqual(caught.exception.code, "read_failed")
        self.assertIn(Path(f.name).name, caught.exception.message)

    def test_an_unknown_suffix_names_what_arrived(self):
        with tempfile.NamedTemporaryFile(suffix=".xyz") as f:
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(f.name)
        self.assertEqual(caught.exception.code, "unsupported_format")
        self.assertIn(".xyz", caught.exception.message)

    def test_a_drawing_with_nothing_but_a_circle_is_read_not_refused(self):
        # It was refused before it was ever drawn: no walls, so the whole file was thrown
        # away. A drawing is drawn for what it has. What it does not have is said in a note.
        with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as f:
            f.write("0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\nX-NOTES\n10\n0\n20\n0\n40\n5\n0\nENDSEC\n0\nEOF\n")
            name = f.name
        out = read_drawing(name)
        self.assertTrue(out["ok"])
        self.assertEqual(out["counts"]["walls"], 0)
        self.assertEqual(out["counts"]["columns"], 0)
        self.assertTrue(any("no walls" in note for note in out["notes"]), out["notes"])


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

    def test_every_count_in_the_answer_has_its_elements_in_the_answer(self):
        # A count on the frame that is missing from the JSON is a number nobody downstream can
        # check. The plates were counted and left out of the model once, and the page said 20
        # plates while the answer carried none.
        out = read_drawing(str(SAMPLE))
        pairs = {"walls": "walls", "openings": "openings", "columns": "columns",
                 "stairs": "stairs", "rooms": "rooms", "plates": "plates",
                 "curved_walls": "curved_walls", "grid_lines": "grid"}
        for count_key, model_key in pairs.items():
            if not out["counts"].get(count_key):
                continue
            self.assertIn(model_key, out["model"], f"{count_key} is counted but {model_key} is absent")
            self.assertEqual(len(out["model"][model_key]), out["counts"][count_key],
                             f"{count_key}: counted {out['counts'][count_key]}, "
                             f"carried {len(out['model'][model_key])}")
        for key in ("ledger", "notes"):
            self.assertIn(key, out["model"], key)

    def test_a_drawing_with_no_preview_says_so_and_names_its_streams(self):
        # /v1/preview is what a page shows beside a refusal. A file with no picture of itself
        # is refused by name, not answered with an empty image.
        status, body = self.get("/v1/preview?path=" + str(SAMPLE).replace("/", "%2F"))
        self.assertEqual(status, 422, body)
        self.assertEqual(body["error"]["code"], "no_preview")
        self.assertIn(SAMPLE.name, body["error"]["message"])

    def test_the_route_still_needs_the_token(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("GET", "/v1/geometry?path=x")
        r = conn.getresponse()
        self.assertEqual(r.status, 401)
        conn.close()


if __name__ == "__main__":
    unittest.main()
