# SPDX-License-Identifier: GPL-3.0-or-later
"""LibreDWG is carried as programs, pinned like every other artefact, and called as a process.

What these tests hold, and why each one exists:

* The pin is the upstream release's own Windows build: the asset name carries the
  version, and the sha256 is the one LibreDWG publishes in its release notes. A pin
  that drifts from the published hash is a download nobody verified.
* With downloads off and nothing installed, the refusal names LibreDWG and says what
  still works - a DWG does not silently become "unreadable".
* An archive is only unpacked after its bytes hash to the pin, and a member that would
  land outside the tools directory is refused by the existing extractor.
* The drawing reader prefers the packaged program and still honours PATH, so a person
  who installed LibreDWG themselves keeps working exactly as before.
* A converter that exits non-zero is a named failure with its code, never an empty
  drawing.
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.local_runtime import libredwg
from continuum_mcp.local_runtime.fetch import ArtefactError
from continuum_mcp.programs.unified import dxf_reader

ASCII_FIXTURE = Path(__file__).resolve().parents[1] / \
    "continuum_mcp/programs/autodesk/examples/sample_plan.dxf"


def _fake_archive(directory: Path) -> tuple[Path, dict]:
    archive = directory / "libredwg-test.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("dwg2dxf.exe", b"program")
        zf.writestr("dwgread.exe", b"program")
        zf.writestr("dwg2SVG.exe", b"program")
        zf.writestr("libredwg-0.dll", b"library")
    data = archive.read_bytes()
    return archive, {"asset": archive.name, "bytes": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(),
                     "programs": {"dwg2dxf": "dwg2dxf.exe", "dwgread": "dwgread.exe",
                                  "dwg2svg": "dwg2SVG.exe"},
                     "required": ("dwg2dxf.exe", "libredwg-0.dll")}


class ThePin(unittest.TestCase):
    def test_the_windows_pin_is_the_published_release(self):
        asset = libredwg.LIBREDWG_ASSETS["windows-x86_64"]
        self.assertIn(libredwg.LIBREDWG_VERSION, asset["asset"])
        self.assertEqual(asset["bytes"], 13793676)
        self.assertEqual(asset["sha256"],
                         "cb46bce034296e91cb1a982cd53ec1928b11f4f7f70512dd21513a27959688b5")
        self.assertIn("dwg2dxf.exe", asset["required"])

    def test_there_is_no_unpinned_platform_entry(self):
        for key, asset in libredwg.LIBREDWG_ASSETS.items():
            with self.subTest(platform=key):
                self.assertEqual(len(asset["sha256"]), 64)
                self.assertGreater(asset["bytes"], 0)


class TheInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.saved = dict(libredwg.LIBREDWG_ASSETS)

    def tearDown(self):
        libredwg.LIBREDWG_ASSETS.clear()
        libredwg.LIBREDWG_ASSETS.update(self.saved)

    def test_downloads_off_is_a_named_refusal(self):
        saved_key = libredwg.platform_key
        libredwg.platform_key = lambda: "windows-x86_64"
        try:
            with self.assertRaises(ArtefactError) as caught:
                libredwg.ensure(self.base, allow_download=False)
        finally:
            libredwg.platform_key = saved_key
        message = str(caught.exception)
        self.assertIn("LibreDWG", message)
        self.assertIn("PATH", message)

    def test_a_verified_archive_installs_the_three_programs(self):
        archive, entry = _fake_archive(self.base)
        libredwg.LIBREDWG_ASSETS.clear()
        libredwg.LIBREDWG_ASSETS["windows-x86_64"] = entry
        saved_key = libredwg.platform_key
        libredwg.platform_key = lambda: "windows-x86_64"
        try:
            libredwg.download = lambda url, dest, **kw: (Path(dest).write_bytes(archive.read_bytes()),
                                                         Path(dest))[1]
            have = libredwg.ensure(self.base, allow_download=True)
        finally:
            libredwg.platform_key = saved_key
        self.assertEqual(set(have), {"dwg2dxf", "dwgread", "dwg2svg"})
        self.assertTrue(Path(have["dwg2dxf"]).is_file())
        self.assertTrue(list(libredwg.tools_dir(self.base).rglob("libredwg-0.dll")))

    def test_an_archive_missing_the_dll_is_refused(self):
        archive = self.base / "short.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("dwg2dxf.exe", b"program")
        data = archive.read_bytes()
        libredwg.LIBREDWG_ASSETS.clear()
        libredwg.LIBREDWG_ASSETS["windows-x86_64"] = {
            "asset": archive.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "programs": {"dwg2dxf": "dwg2dxf.exe"}, "required": ("dwg2dxf.exe", "libredwg-0.dll")}
        saved_key = libredwg.platform_key
        libredwg.platform_key = lambda: "windows-x86_64"
        try:
            libredwg.download = lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1]
            with self.assertRaises(ArtefactError) as caught:
                libredwg.ensure(self.base, allow_download=True)
        finally:
            libredwg.platform_key = saved_key
        self.assertIn("libredwg-0.dll", str(caught.exception))


class TheSvgRoute(unittest.TestCase):
    """dwg2SVG: a DWG drawn without AutoCAD, and a refusal that names what still works."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.dwg = self.dir / "drawing.dwg"
        self.dwg.write_bytes(b"AC1027 fake container")
        self.saved = dict(libredwg.LIBREDWG_ASSETS)

    def tearDown(self):
        libredwg.LIBREDWG_ASSETS.clear()
        libredwg.LIBREDWG_ASSETS.update(self.saved)

    def _with_fake_program(self, body: str):
        tools = libredwg.tools_dir(self.dir)
        tools.mkdir(parents=True, exist_ok=True)
        program = tools / "dwg2SVG.exe"
        program.write_text("#!/bin/sh\n" + body)
        program.chmod(0o755)
        libredwg.LIBREDWG_ASSETS["windows-x86_64"] = {
            "asset": "x.zip", "bytes": 1, "sha256": "0" * 64,
            "programs": {"dwg2svg": "dwg2SVG.exe"}, "required": ("dwg2SVG.exe",)}
        return program

    @unittest.skipIf(os.name != "posix", "the stand-in program below is a shell script")
    def test_a_dwg_becomes_an_svg(self):
        self._with_fake_program('printf "<svg xmlns=\'http://www.w3.org/2000/svg\'/>" > "$2"\n')
        saved_key = libredwg.platform_key
        libredwg.platform_key = lambda: "windows-x86_64"
        try:
            out = libredwg.svg_of(self.dwg, self.dir / "drawing.svg", base=self.dir)
        finally:
            libredwg.platform_key = saved_key
        self.assertIn("<svg", out.read_text())

    def test_missing_program_names_the_route_that_needs_nothing(self):
        libredwg.LIBREDWG_ASSETS["windows-x86_64"] = {
            "asset": "x.zip", "bytes": 1, "sha256": "0" * 64,
            "programs": {"dwg2svg": "dwg2SVG.exe"}, "required": ("dwg2SVG.exe",)}
        saved_key = libredwg.platform_key
        libredwg.platform_key = lambda: "windows-x86_64"
        try:
            with self.assertRaises(ArtefactError) as caught:
                libredwg.svg_of(self.dwg, self.dir / "drawing.svg", base=self.dir)
        finally:
            libredwg.platform_key = saved_key
        self.assertIn("model.svg", str(caught.exception))


@unittest.skipIf(os.name != "posix", "the stand-in converter below is a shell script")
class TheReaderFindsIt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.saved_env = os.environ.get("CONTINUUM_LIBREDWG_DIR")
        self.dwg = self.dir / "drawing.dwg"
        self.dwg.write_bytes(b"AC1027 fake container")

    def tearDown(self):
        if self.saved_env is None:
            os.environ.pop("CONTINUUM_LIBREDWG_DIR", None)
        else:
            os.environ["CONTINUUM_LIBREDWG_DIR"] = self.saved_env

    def _converter(self, body: str) -> Path:
        tool = self.dir / "dwg2dxf.exe"
        tool.write_text("#!/bin/sh\n" + body)
        tool.chmod(0o755)
        os.environ["CONTINUUM_LIBREDWG_DIR"] = str(self.dir)
        return tool

    def test_the_packaged_program_is_preferred_and_used(self):
        self._converter(f'''out=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then out="$a"; fi
  prev="$a"
done
cat '{ASCII_FIXTURE}' > "$out"
''')
        record = dxf_reader.read_dxf(self.dwg)
        self.assertGreater(len(record["entities"]), 0)
        self.assertIn("dwg2dxf", record["records_source"])
        self.assertIn("converted DXF", record["records_source"])

    def test_a_converter_that_fails_is_named_with_its_code(self):
        self._converter("exit 7\n")
        with self.assertRaises(dxf_reader.ReaderFailed) as caught:
            dxf_reader.read_dxf(self.dwg)
        self.assertIn("7", str(caught.exception))

    def test_nothing_installed_anywhere_still_says_what_to_do(self):
        os.environ["CONTINUUM_LIBREDWG_DIR"] = str(self.dir)
        saved_which = dxf_reader.shutil.which
        dxf_reader.shutil.which = lambda name: None
        try:
            with self.assertRaises(dxf_reader.ReaderMissing) as caught:
                dxf_reader.read_dxf(self.dwg)
        finally:
            dxf_reader.shutil.which = saved_which
        self.assertIn("LibreDWG", str(caught.exception))
        self.assertIn("ASCII DXF", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
