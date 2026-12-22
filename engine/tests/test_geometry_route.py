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


class mock_environ:
    """Patch os.environ for the duration of a call, restoring every key it touched."""

    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for key, value in self.values.items():
            self.saved[key] = os.environ.get(key)
            os.environ[key] = value
        return self

    def __exit__(self, *exc):
        for key, was in self.saved.items():
            if was is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = was
        return False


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
        # A real drawing of his came through this same route with 0 openings while the floor
        # passed: the sample's four doors are blocks, and a count that only has to be positive
        # says nothing about the doors a drawing draws as linework. A number is a measurement;
        # a floor is a hope.
        self.assertEqual(out["counts"]["openings"], 4)
        # The verify is the program's, not this route's: its own counts and its own issues.
        self.assertEqual(out["verify"]["errors"], 0)
        self.assertTrue(out["verify"]["ok"])
        self.assertIn("issues", out["verify"])
        self.assertIn("disclaimer", out["verify"])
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

    def test_a_column_placed_as_a_block_is_a_column(self):
        """An INSERT whose block name says column is a column, sized by what the block draws."""
        block_name = "COLUMN_400"
        body = [
            (0, "SECTION"), (2, "BLOCKS"),
            (0, "BLOCK"), (8, "0"), (2, block_name), (70, 0), (10, 0), (20, 0), (30, 0),
            (0, "LWPOLYLINE"), (8, "0"), (90, 4), (70, 1),
            (10, -200), (20, -200), (10, 200), (20, -200), (10, 200), (20, 200), (10, -200), (20, 200),
            (0, "ENDBLK"), (8, "0"),
            (0, "ENDSEC"),
            (0, "SECTION"), (2, "ENTITIES"),
            (0, "LINE"), (8, "A-WALL"), (10, 0), (20, 0), (11, 5000), (21, 0),
            (0, "LINE"), (8, "A-WALL"), (10, 0), (20, 200), (11, 5000), (21, 200),
            (0, "INSERT"), (8, "0_INSERT_BLOCK"), (2, block_name), (10, 2500), (20, 100),
            (0, "ENDSEC"), (0, "EOF"),
        ]
        text = "".join(f"{code}\n{value}\n" for code, value in body)
        with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as f:
            f.write(text)
            name = f.name
        self.addCleanup(lambda: Path(name).unlink(missing_ok=True))
        out = read_drawing(name)
        self.assertEqual(out["counts"]["columns"], 1)
        column = out["model"]["columns"][0]
        self.assertEqual((round(column["width"]), round(column["depth"])), (400, 400))
        self.assertEqual((round(column["center"][0]), round(column["center"][1])), (2500, 100))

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
        # Four flights, not five. The four stair cores at the corners of the plan hold 28
        # drawn lines each; the fifth "stair" was a 23.5 m box - the section lines that cross
        # the whole drawing, walked into one cluster by a 300 mm tolerance that chained from
        # core to core. A stair is a flight with treads in it, and this drawing has four.
        self.assertEqual(out["counts"]["stairs"], 4)
        flights = out["model"]["stairs"]
        self.assertEqual(sorted(round(s["width"]) for s in flights), [2700, 2700, 2700, 2700])
        # The treads are the flight's own property, not elements of their own: 14 goings of
        # 228.6 mm and a 214.3 mm riser over a 3 m storey, from 28 drawn lines.
        self.assertEqual(sorted({s["steps"] for s in flights}), [14])
        self.assertEqual(sorted({round(s["tread"], 1) for s in flights}), [228.6])
        self.assertEqual(sorted({round(s["riser"], 1) for s in flights}), [214.3])
        self.assertEqual(sorted({s["source"]["elements"] for s in flights}), [28])
        # 99 columns, all of them INSERTs of pb-bt-column_hanging_25/29/33: the page drew
        # them as dots while the header counted none, because a column was only ever looked
        # for on a closed polyline.
        self.assertEqual(out["counts"]["columns"], 99)
        sizes = sorted({round(c["width"]) for c in out["model"]["columns"]})
        self.assertEqual(sizes, [250, 290, 330], "the size is what the block draws")
        # Every opening carries the layer it was drawn on. Without it the page had 292 holes in
        # walls and could not say what any of them was: the glass panels, the window family and
        # the door family arrived as one anonymous list, and no rule about a layer could name
        # them. Measured on this drawing: 144 on a_bu_glass_s, 84 on a_bu_door_s, 64 on
        # a_bu_window_s - the same 292, every one of them named.
        layers = [o.get("layer") or "" for o in out["model"]["openings"]]
        self.assertEqual(sum(1 for l in layers if l), 292, "no opening may arrive without its layer")
        by_layer = {}
        for l in layers:
            by_layer[l] = by_layer.get(l, 0) + 1
        self.assertEqual(by_layer.get("a_bu_glass_s"), 144, by_layer)
        self.assertEqual(by_layer.get("a_bu_door_s"), 84, by_layer)
        self.assertEqual(by_layer.get("a_bu_window_s"), 64, by_layer)

    def test_a_missing_file_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("/no/such/drawing.dxf")
        self.assertEqual(caught.exception.code, "not_found")

    def test_no_path_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("")
        self.assertEqual(caught.exception.code, "no_path")

    def test_a_dwg_with_no_converter_is_named_and_says_it_was_not_read(self):
        """A DWG with no converter is not an empty drawing and not a request to the person.

        What the page must say: which file, that it was not read, and why. What it must not
        say any more: "save it as DXF" - the conversion is the app's job. The converter is
        forced absent here, so this case pins the absent branch on a machine that has one.
        """
        from unittest import mock
        with tempfile.NamedTemporaryFile(suffix=".dwg", delete=False) as f:
            f.write(b"AC1015" + b"\0" * 64)
            name = f.name
        try:
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DWG2DXF", None)
                with mock.patch("shutil.which", return_value=None):
                    with self.assertRaises(GeometryRefused) as caught:
                        read_drawing(name)
        finally:
            os.unlink(name)
        self.assertEqual(caught.exception.code, "dwg_no_converter")
        # One sentence, the same one the reader in drawing/dwg_route.py says.
        self.assertEqual(
            caught.exception.message,
            f"dwg2dxf is not available, so {Path(name).name} was not read. "
            "The drawing is not empty; the converter is missing.",
        )

    def _fake_converter(self, folder: Path, dxf: str, code: int = 0) -> Path:
        """A stand-in dwg2dxf: it records the arguments it was given and writes what it is told.

        The route under test is the app's own - it finds this on PATH exactly as it would find
        the real one - so nothing about the lookup or the call shape is stubbed out.
        """
        log = folder / "calls.log"
        script = folder / "dwg2dxf"
        script.write_text(
            "#!%s\n"
            "import sys, json, pathlib\n"
            "args = sys.argv[1:]\n"
            "pathlib.Path(%r).open('a').write(json.dumps(args) + chr(10))\n"
            "out = args[args.index('-o') + 1]\n"
            "pathlib.Path(out).write_text(%r)\n"
            "sys.exit(%d)\n" % (sys.executable, str(log), dxf, code)
        )
        script.chmod(0o755)
        if os.name == "nt":
            # Windows finds a command on PATH by its PATHEXT extension, and this stand-in has
            # none: the extensionless script was invisible to shutil.which there, so the route
            # found the real dwg2dxf.exe instead, converted a file of zeros, and came back with
            # "the DXF carries no entities in its model space" (run 50829237370). The .cmd is the
            # same program under the name Windows looks for.
            cmd = folder / "dwg2dxf.cmd"
            cmd.write_text("@echo off\r\n\"%s\" \"%s\" %%*\r\n" % (sys.executable, script))
        return log

    def test_a_converter_on_path_reads_the_dwg_and_leaves_nothing_behind(self):
        """The converted path really runs, and it costs the person nothing on disk.

        Two parallel lines on a wall layer is a trivial DXF, and it is enough to prove the
        route: the model comes back through the same reader as any DXF, the record says the
        libre route ran, the original's bytes are untouched, and the scratch copy the
        converter wrote is gone before read_drawing returns.
        """
        trivial = ("0\nSECTION\n2\nENTITIES\n"
                   "0\nLINE\n8\nWALL\n10\n0\n20\n0\n11\n4000\n21\n0\n"
                   "0\nLINE\n8\nWALL\n10\n0\n20\n200\n11\n4000\n21\n200\n"
                   "0\nENDSEC\n0\nEOF\n")
        before_scratch = set(Path(tempfile.gettempdir()).glob("continuum-dwg-*"))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            dwg = root / "ground floor.dwg"
            dwg.write_bytes(b"AC1015" + b"\0" * 64)
            was = dwg.stat()
            log = self._fake_converter(root, trivial)
            with mock_environ(PATH=str(root) + os.pathsep + os.environ.get("PATH", ""),
                              DWG2DXF=""):
                out = read_drawing(str(dwg))
            calls = [json.loads(line) for line in log.read_text().strip().splitlines()]
            after = dwg.stat()
            raw = dwg.read_bytes()
        self.assertTrue(out["ok"])
        self.assertEqual(out["route"], "libre")
        self.assertEqual(out["path"], str(dwg))
        self.assertEqual(out["name"], "ground floor")
        # One wall, measured on this fixture: two parallel lines on a wall layer are a wall,
        # and a floor of "at least one" would pass a reader that returned a different number.
        self.assertEqual(out["counts"]["walls"], 1)
        # The converter was given the drawing he opened, and wrote somewhere of the route's
        # choosing rather than beside it.
        self.assertEqual(len(calls), 1)
        self.assertIn(str(dwg), calls[0])
        written = calls[0][calls[0].index("-o") + 1]
        self.assertIn("continuum-dwg-", written)
        self.assertFalse(Path(written).exists())
        # His file is the same file: same bytes, same size, same modification time.
        self.assertEqual(after.st_size, was.st_size)
        self.assertEqual(after.st_mtime_ns, was.st_mtime_ns)
        self.assertEqual(raw, b"AC1015" + b"\0" * 64)
        # No scratch folder survives this read, not even an empty one.
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("continuum-dwg-*")), before_scratch)

    def test_a_converter_that_fails_names_the_file_and_cleans_up(self):
        """A converter that runs and fails is a refusal with its reason, not a 500 and not a leak."""
        before_scratch = set(Path(tempfile.gettempdir()).glob("continuum-dwg-*"))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            dwg = root / "site plan.dwg"
            dwg.write_bytes(b"AC1015" + b"\0" * 64)
            self._fake_converter(root, "", code=3)
            with mock_environ(PATH=str(root) + os.pathsep + os.environ.get("PATH", ""),
                              DWG2DXF=""):
                with self.assertRaises(GeometryRefused) as caught:
                    read_drawing(str(dwg))
        self.assertEqual(caught.exception.code, "dwg_convert_failed")
        self.assertIn("site plan.dwg", caught.exception.message)
        self.assertIn("was not read", caught.exception.message)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("continuum-dwg-*")), before_scratch)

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


class BinaryDxfTests(unittest.TestCase):
    """A binary DXF is the same drawing in a different envelope, not a refusal."""

    @staticmethod
    def _to_binary(path: str) -> bytes:
        import struct
        from continuum_mcp.programs.autodesk.tools import dxf as D
        lines = Path(path).read_text(errors="replace").split("\n")
        pairs, i = [], 0
        while i + 1 < len(lines):
            code = lines[i].strip()
            if code.lstrip("-").isdigit():
                pairs.append((int(code), lines[i + 1].strip())); i += 2
            else:
                i += 1
        out = bytearray(D.BINARY_SIG)
        for code, value in pairs:
            out.append(code) if 0 <= code < 255 else (out.append(255), out.extend(code.to_bytes(2, "little")))
            if code in D._STR_CODES:
                out += value.encode("utf-8") + b"\x00"
            elif code in D._DBL_CODES:
                out += struct.pack("<d", float(value))
            elif code in D._INT16_CODES:
                out += struct.pack("<h", int(float(value)))
            elif code in D._INT32_CODES:
                out += struct.pack("<i", int(float(value)))
            elif 290 <= code <= 299:
                out.append(int(float(value)))
            else:
                raise AssertionError(f"the test cannot encode group code {code}")
        return bytes(out)

    def test_a_binary_dxf_reads_as_the_same_drawing(self):
        from continuum_mcp.programs.autodesk.tools import dxf as D
        ascii_path = str(Path(__file__).resolve().parents[1]
                         / "continuum_mcp/programs/autodesk/examples/sample_plan.dxf")
        raw = self._to_binary(ascii_path)
        self.assertTrue(raw.startswith(D.BINARY_SIG))
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "plan_binary.dxf"
            binary.write_bytes(raw)
            a = D.read_dxf(ascii_path)
            b = D.read_dxf(str(binary))
            self.assertEqual(len(a["entities"]), len(b["entities"]))
            ma = read_drawing(ascii_path)["model"]
            mb = read_drawing(str(binary))["model"]
            for key in ("walls", "openings", "columns", "stairs"):
                self.assertEqual(len(ma.get(key) or []), len(mb.get(key) or []), key)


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
        # The same file as the first test in this class, so the same five walls: a number, not
        # a floor. The floor passed while the app path returned a count nobody had measured.
        self.assertEqual(body["counts"]["walls"], 5)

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
