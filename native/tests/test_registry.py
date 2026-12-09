"""The registry refuses by name, and never answers with an empty scene.

Every test here runs the real registry against the real built entry points on
this machine, where no Autodesk product is installed. What it proves: each
program that has an entry point is reached, and the answer is a named refusal.
What it does not prove: that any reader reads a file inside its product.
"""

import hashlib
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE = os.path.dirname(HERE)
sys.path.insert(0, NATIVE)

import registry  # noqa: E402

DOTNET_PROGRAMS = ["3dsmax", "autocad", "civil3d_native", "inventor", "navisworks", "revit"]


class Probes(unittest.TestCase):
    """The refusal must come from a type that loads no product type.

    The Reader types hold members typed by their product, so asking the Reader
    type itself made the runtime resolve RevitAPI before Check() could answer:
    on this host that surfaced as a FileNotFoundException wrapped in
    HostUnavailable, which names a file and not the product. Each assembly now
    carries a Probe that touches only the contract, and the registry asks it
    first. These tests hold that shape in place.
    """

    def test_each_dotnet_program_declares_a_probe_type(self):
        for program in DOTNET_PROGRAMS:
            entry = registry.PROGRAMS[program]
            self.assertIn("probe", entry, program)
            self.assertTrue(entry["probe"].endswith(".Probe"), program)

    def test_assembly_path_matches_the_declared_runtime(self):
        """With two builds of one assembly, the registry must pick the declared one.

        Revit is now built for net8 (Revit 2026) and net10 (Revit 2027). Sorted paths
        would hand this .NET 8 host the net10 build, which cannot load, and the
        refusal would be about our folder layout instead of the product.
        """
        for program in DOTNET_PROGRAMS:
            entry = registry.PROGRAMS[program]
            path = registry._assembly_path(entry)
            if path is None:
                continue
            self.assertEqual(os.path.basename(os.path.dirname(path)), entry["runtime"], program)

    def test_each_dotnet_program_refuses_by_product_name_not_by_host(self):
        import tempfile
        handle, path = tempfile.mkstemp(suffix=".bin")
        os.close(handle)
        try:
            for program in DOTNET_PROGRAMS:
                with self.assertRaises(registry.ProductNotInstalled, msg=program) as caught:
                    registry.read(path, program=program)
                exc = caught.exception
                self.assertEqual(exc.product, registry.PROGRAMS[program]["product"])
                self.assertTrue(exc.probed, program)
                self.assertIn("=", exc.probed)
        finally:
            os.unlink(path)


class Declarations(unittest.TestCase):
    def test_every_program_the_task_names_is_declared(self):
        for program in ["revit", "inventor", "navisworks", "3dsmax", "fusion", "autocad",
                        "civil3d_native", "civil3d_landxml", "maya"]:
            self.assertIn(program, registry.PROGRAMS)

    def test_each_dotnet_program_declares_its_assembly_and_type(self):
        for program in DOTNET_PROGRAMS:
            entry = registry.PROGRAMS[program]
            self.assertEqual(entry["kind"], "dotnet")
            self.assertTrue(entry["assembly"].endswith(".dll"), program)
            self.assertTrue(entry["type"].startswith("AdskScene."), program)
            self.assertFalse(entry["run_inside_product"], program)
            self.assertTrue(entry["compiled_against"], program)

    def test_fusion_is_declared_with_no_entry_point_and_a_reason(self):
        entry = registry.PROGRAMS["fusion"]
        self.assertEqual(entry["kind"], "none")
        self.assertIn("Fusion", entry["reason"])


class Refusals(unittest.TestCase):
    def test_unknown_program_raises_no_entry_point(self):
        with self.assertRaises(registry.NoEntryPoint) as caught:
            registry.read("x.rvt", program="not-a-program")
        self.assertIn("no entry point", str(caught.exception))

    def test_fusion_raises_no_entry_point_naming_the_reason(self):
        with self.assertRaises(registry.NoEntryPoint) as caught:
            registry.read("bracket.f3d")
        self.assertIn("Fusion", str(caught.exception))
        self.assertIn("adsk.core", str(caught.exception))

    def test_unknown_extension_raises_rather_than_guessing(self):
        with self.assertRaises(registry.NoEntryPoint):
            registry.read("mystery.zzz")

    def test_each_dotnet_entry_point_refuses_by_name(self):
        seen = {}
        for program in DOTNET_PROGRAMS:
            entry = registry.PROGRAMS[program]
            with self.assertRaises((registry.ProductNotInstalled, registry.HostUnavailable)) as caught:
                registry.read("sample", program=program)
            message = str(caught.exception)
            self.assertIn(entry["product"], message, program)
            self.assertIn("refusal, not an empty scene", message, program)
            seen[program] = message
        # one line per program for the record, in the run log
        for program in DOTNET_PROGRAMS:
            print("%-14s %s" % (program, seen[program].split(".")[0]))


class NoDefaultYear(unittest.TestCase):
    """Amr's rule: the year comes from the file, never from the build.

    A reader that writes a literal year into program_version is answering with a
    release that may not be the one executing. This scans the sources so the rule
    cannot drift back in silently.
    """

    def test_no_reader_writes_a_literal_year_into_the_reply(self):
        import glob
        import re
        pattern = re.compile(r'ProgramVersion\s*=\s*"\d{4}')
        const = re.compile(r'ProductVersion\s*=\s*"')
        for path in sorted(glob.glob(os.path.join(NATIVE, "*", "Reader.cs"))):
            source = open(path).read()
            self.assertIsNone(pattern.search(source), path)
            self.assertIsNone(const.search(source), path)

    def test_every_unknown_year_says_unknown(self):
        import glob
        for path in sorted(glob.glob(os.path.join(NATIVE, "*", "Reader.cs"))):
            source = open(path).read()
            self.assertIn("program_version_unknown", source, path)


class MaxFileVersion(unittest.TestCase):
    """The 3ds Max year is read from the file through MAXScript.

    The arithmetic is the documented mapping, and the reader must keep calling
    getMaxFileVersionData rather than falling back to a default.
    """

    def test_the_documented_example_maps_to_the_documented_year(self):
        # Autodesk: #(13000, 16000) is a file saved by 3ds Max 2014 (saved as 2011).
        self.assertEqual(16000 // 1000 + 1998, 2014)
        self.assertEqual(24000 // 1000 + 1998, 2022)
        self.assertEqual(28000 // 1000 + 1998, 2026)

    def test_the_reader_asks_maxscript_for_the_file_version(self):
        source = open(os.path.join(NATIVE, "max", "Reader.cs")).read()
        self.assertIn("getMaxFileVersionData", source)
        self.assertIn("ExecuteMAXScriptScript", source)
        self.assertIn("MAXScript-Help", source)


class Extensions(unittest.TestCase):
    def test_extensions_map_to_their_program(self):
        self.assertEqual(registry.BY_EXTENSION[".rvt"], "revit")
        self.assertEqual(registry.BY_EXTENSION[".iam"], "inventor")
        self.assertEqual(registry.BY_EXTENSION[".nwd"], "navisworks")
        self.assertEqual(registry.BY_EXTENSION[".max"], "3dsmax")
        self.assertEqual(registry.BY_EXTENSION[".f3d"], "fusion")


class PythonReaders(unittest.TestCase):
    """The server's one entry point has to read a real file, not refuse to try.

    Until this change `registry.read()` answered the two Python readers with "this
    registry does not import it", so no single call in this tree returned a scene
    for any real file. These tests read the real scenes committed under
    `maya-reader/samples` and the real export under `civil3d-reader/samples`
    through `registry.read(path)` with the program taken from the extension,
    which is how a caller reaches them.
    """

    def path(self, *parts):
        return os.path.join(registry.REPO, *parts)

    def test_each_python_reader_declares_its_refusal_type(self):
        for program, entry in registry.PROGRAMS.items():
            if entry["kind"] == "python":
                self.assertIn("refuses", entry, program)

    def test_maya_reads_a_real_scene_through_the_registry(self):
        path = self.path("maya-reader", "samples", "cube.ma")
        doc = registry.read(path)
        self.assertEqual(doc["schema"], registry.SCHEMA)
        self.assertEqual(doc["program"], "maya")
        self.assertEqual(doc["program_version"], "Maya 2017")
        self.assertEqual(doc["counts"]["nodes"], 19)
        self.assertEqual(doc["counts"]["statements"], 147)
        self.assertEqual(doc["counts"]["unparsed"], 0)
        with open(path, "rb") as handle:
            self.assertEqual(doc["file"]["sha256"], hashlib.sha256(handle.read()).hexdigest())

    def test_maya_binary_scene_is_refused_by_name_through_the_registry(self):
        handle, path = tempfile.mkstemp(suffix=".mb")
        os.close(handle)
        try:
            with self.assertRaises(registry.FormatRefused) as caught:
                registry.read(path)
            self.assertIn(".mb", str(caught.exception))
            self.assertIn("not an empty scene", str(caught.exception))
        finally:
            os.unlink(path)

    def test_a_dwg_handed_to_the_maya_reader_is_refused_by_its_own_sentence(self):
        """A file of another program's format is a refusal, not an empty scene."""
        handle, path = tempfile.mkstemp(suffix=".ma")
        with open(path, "wb") as fh:
            fh.write(b"AC1027" + b"\x00" * 64)
        try:
            with self.assertRaises(registry.FormatRefused) as caught:
                registry.read(path)
            self.assertIn("not a Maya ASCII scene", str(caught.exception))
        finally:
            os.unlink(path)

    def test_civil3d_landxml_reads_a_real_export_through_the_registry(self):
        path = self.path("civil3d-reader", "samples", "civil3d",
                         "GSG_features_profiles-9982655d.xml")
        doc = registry.read(path)
        self.assertEqual(doc["schema"], registry.SCHEMA)
        self.assertEqual(doc["program"], "civil3d")
        self.assertEqual(doc["counts"]["elements_total"], 10570)
        self.assertEqual(doc["counts"]["elements_read"], 10057)
        self.assertEqual(doc["counts"]["elements_refused"], 496)
        self.assertEqual(doc["counts"]["elements_container"], 17)


if __name__ == "__main__":
    unittest.main()
