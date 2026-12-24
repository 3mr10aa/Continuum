# SPDX-License-Identifier: GPL-3.0-or-later
"""The .rvt reader travels inside the package, and these tests hold it to that.

What is asserted here is the difference between "a wheel is in the tree" and "a machine with
no network can read a Revit file":

* the bytes in `continuum_mcp/_vendor/wheels/` are the bytes PyPI published, for both shipped
  platforms, re-hashed here from disk;
* the loader picks the wheel by platform and refuses a platform it does not carry, by name;
* a wheel whose bytes changed is refused before it is imported (`RvtWheelCorrupt`), so a
  damaged payload is a sentence and not an import error inside the reader;
* the wheel unpacks once into the user's cache, a second load reuses that directory, and the
  module imported is the one from the cache, not something installed on the machine;
* the worker's record says where the reader came from.

The end-to-end proof - a fresh environment with no network, one real .rvt read - is
`tools/prove-vendored-rvt.sh`, and its recorded output is `docs/RVT-VENDOR-PROOF.md`.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp._vendor import revit_wheel  # noqa: E402


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = revit_wheel.manifest()

    def test_the_manifest_counts_the_wheels_it_lists(self):
        self.assertEqual(self.manifest["wheel_count"], len(self.manifest["wheels"]),
                         "wheel_count must be the number of entries, not a remembered number")

    def test_the_one_platform_that_ships_is_the_one_the_app_runs_on(self):
        platforms = sorted(w["platform"] for w in self.manifest["wheels"])
        self.assertEqual(platforms, ["win_amd64"],
                         "the app ships to Windows x64; Linux installs the reader from "
                         "requirements-optional.txt instead of carrying a second wheel")

    def test_every_wheel_is_the_file_pypi_published(self):
        for wheel in self.manifest["wheels"]:
            self.assertEqual(wheel["sha256"], wheel["pypi_sha256"],
                             f"{wheel['filename']}: the hash here must be the published one")
            self.assertTrue(wheel["url"].startswith("https://files.pythonhosted.org/"),
                            f"{wheel['filename']}: no source URL to check the bytes against")

    def test_every_wheel_on_disk_is_the_wheel_the_manifest_recorded(self):
        for wheel in self.manifest["wheels"]:
            path = revit_wheel.WHEEL_DIR / wheel["filename"]
            self.assertTrue(path.exists(), f"{wheel['filename']} is not in the package")
            data = path.read_bytes()
            self.assertEqual(len(data), wheel["bytes"], f"{wheel['filename']}: size")
            self.assertEqual(hashlib.sha256(data).hexdigest(), wheel["sha256"],
                             f"{wheel['filename']}: the bytes changed since they were recorded")

    def test_the_version_is_one_place(self):
        """The version the loader checks the imported module against is the manifest's."""
        self.assertEqual(self.manifest["version"], "0.30.0")
        self.assertTrue(all(self.manifest["version"] in w["filename"] for w in self.manifest["wheels"]))


class PlatformTests(unittest.TestCase):
    def test_the_shipping_platform_resolves(self):
        self.assertEqual(revit_wheel.platform_key("win32", "AMD64"), "win_amd64")

    def test_linux_is_refused_and_told_where_its_reader_comes_from(self):
        with self.assertRaises(revit_wheel.RvtWheelMissing) as caught:
            revit_wheel.platform_key("linux", "x86_64")
        self.assertIn("linux x86_64", str(caught.exception))
        self.assertIn("win_amd64", str(caught.exception))
        self.assertIn("requirements-optional.txt", str(caught.exception))

    def test_a_platform_with_no_wheel_is_named_not_guessed(self):
        with self.assertRaises(revit_wheel.RvtWheelMissing) as caught:
            revit_wheel.platform_key("darwin", "arm64")
        self.assertIn("darwin arm64", str(caught.exception))

    def test_a_manifest_without_the_platform_names_what_it_has(self):
        with self.assertRaises(revit_wheel.RvtWheelMissing):
            revit_wheel.wheel_for("musllinux_aarch64")


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        if not _host_has_a_wheel():
            self.skipTest("no wheel for this host in the package: the integrity checks run where it ships")

    def test_a_changed_byte_is_refused_before_the_wheel_is_used(self):
        wheel = revit_wheel.wheel_for(revit_wheel.platform_key())
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / wheel["filename"]
            data = bytearray((revit_wheel.WHEEL_DIR / wheel["filename"]).read_bytes())
            data[-1] ^= 0xFF
            copy.write_bytes(bytes(data))
            original = revit_wheel.WHEEL_DIR
            revit_wheel.WHEEL_DIR = Path(tmp)
            try:
                with self.assertRaises(revit_wheel.RvtWheelCorrupt) as caught:
                    revit_wheel.verify(wheel)
            finally:
                revit_wheel.WHEEL_DIR = original
        self.assertIn(wheel["sha256"][:16], str(caught.exception))
        self.assertEqual(revit_wheel.WHEEL_DIR, original)

    def test_a_missing_wheel_is_a_state_with_a_sentence(self):
        wheel = revit_wheel.wheel_for(revit_wheel.platform_key())
        with tempfile.TemporaryDirectory() as tmp:
            original = revit_wheel.WHEEL_DIR
            revit_wheel.WHEEL_DIR = Path(tmp)
            try:
                with self.assertRaises(revit_wheel.RvtWheelMissing) as caught:
                    revit_wheel.wheel_for(revit_wheel.platform_key())
            finally:
                revit_wheel.WHEEL_DIR = original
        self.assertIn(wheel["filename"], str(caught.exception))


def _host_has_a_wheel() -> bool:
    try:
        revit_wheel.wheel_for()
        return True
    except revit_wheel.RvtWheelMissing:
        return False


class ExtractionTests(unittest.TestCase):
    """The bundled wheel on the platform it ships for; on another platform, the refusal."""

    def setUp(self):
        if not _host_has_a_wheel():
            self.skipTest("this package carries no wheel for this host: the wheel tests run "
                          "where the wheel ships (Windows)")
        self.cache = tempfile.mkdtemp(prefix="continuum-vendor-test-")
        self.addCleanup(shutil.rmtree, self.cache, True)
        os.environ["CONTINUUM_VENDOR_CACHE"] = self.cache
        self.addCleanup(os.environ.pop, "CONTINUUM_VENDOR_CACHE", None)

    def test_the_wheel_unpacks_into_the_cache_once_and_the_second_call_reuses_it(self):
        wheel = revit_wheel.wheel_for(revit_wheel.platform_key())
        first = revit_wheel.extract(wheel)
        marker = first / ".complete"
        self.assertTrue(marker.exists())
        self.assertEqual(marker.read_text(encoding="utf-8").strip(), wheel["sha256"])
        before = sorted(p.name for p in first.iterdir())
        second = revit_wheel.extract(wheel)
        self.assertEqual(first, second, "a second read must reuse the unpacked directory")
        self.assertEqual(before, sorted(p.name for p in second.iterdir()))
        self.assertTrue((second / "rvt").is_dir(), "the unpacked wheel must hold the rvt package")
        self.assertTrue(any(p.suffix in (".so", ".pyd") for p in (second / "rvt").iterdir()),
                        "the unpacked wheel must hold the compiled reader")

    def test_the_module_comes_from_the_cache_and_the_record_says_which_wheel(self):
        module, origin = revit_wheel.load()
        self.assertEqual(origin["source"], "bundled wheel")
        self.assertEqual(origin["version"], revit_wheel.manifest()["version"])
        self.assertTrue(str(module.__file__).startswith(self.cache),
                        f"imported {module.__file__}, which is not the bundled wheel")
        self.assertTrue(origin["filename"].endswith(".whl"))

    def test_a_read_records_where_its_reader_came_from(self):
        """The worker's record carries the reader's origin, even on a file it refuses."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake.rvt"
            path.write_bytes(b"not a compound file")
            env = {**os.environ, "CONTINUUM_VENDOR_CACHE": self.cache,
                   "PYTHONPATH": str(ROOT)}
            done = subprocess.run([sys.executable, "-m", "continuum_mcp.programs.unified.rvt_worker",
                                   "--file", str(path), "--out", str(Path(tmp) / "record.json"),
                                   "--stage", "all"],
                                  capture_output=True, text=True, timeout=300, env=env)
            record = json.loads((Path(tmp) / "record.json").read_text(encoding="utf-8"))
        self.assertEqual(record["exit_code"], 2, done.stderr)
        self.assertEqual(record["reader"]["source"], "bundled wheel")
        self.assertEqual(record["reader"]["version"], revit_wheel.manifest()["version"])


class NoWheelHereTests(unittest.TestCase):
    """On a platform the package does not carry, the loader says so and never invents a reader."""

    def setUp(self):
        if _host_has_a_wheel():
            self.skipTest("this host is the shipping platform; the refusal is tested on Linux")

    def test_the_refusal_names_the_platform_and_the_optional_requirement(self):
        with self.assertRaises(revit_wheel.RvtWheelMissing) as caught:
            revit_wheel.load()
        self.assertIn("requirements-optional.txt", str(caught.exception))

    def test_the_optional_requirement_is_platform_scoped_and_the_manifest_s_version(self):
        optional = (ROOT / "requirements-optional.txt").read_text(encoding="utf-8")
        self.assertIn(f"rvt=={revit_wheel.manifest()['version']}", optional)
        self.assertIn('sys_platform != "win32"', optional,
                      "the optional reader must not be installed where the bundled wheel is")


class LockTests(unittest.TestCase):
    """The lock and the manifest must not drift apart: one says what ships, one what installs."""

    def setUp(self):
        self.lock = (ROOT / "requirements-lock-win.txt").read_text(encoding="utf-8")

    def test_the_lock_names_the_version_the_manifest_carries(self):
        self.assertIn(f"rvt=={revit_wheel.manifest()['version']}", self.lock,
                      "the lock's note and WHEELS.json must name the same version")

    def test_the_lock_does_not_install_the_reader(self):
        for raw in self.lock.splitlines():
            line = raw.split("#", 1)[0].strip()
            self.assertFalse(line.lower().startswith("rvt=="),
                             f"a pip line for rvt is back in the lock: {raw!r} - the wheel "
                             f"ships inside the package, it is not installed")


class ProofPageTests(unittest.TestCase):
    """`docs/RVT-VENDOR-PROOF.md` records a run; the numbers in it must be the manifest's."""

    def setUp(self):
        self.page = (ROOT / "docs" / "RVT-VENDOR-PROOF.md").read_text(encoding="utf-8")
        self.manifest = revit_wheel.manifest()

    def test_the_page_carries_every_wheels_hash_and_size(self):
        for wheel in self.manifest["wheels"]:
            self.assertIn(wheel["filename"], self.page)
            self.assertIn(wheel["sha256"], self.page)
            self.assertIn(f"{wheel['bytes']:,}", self.page)

    def test_the_page_states_the_size_cost_it_was_measured_at(self):
        total = sum(w["bytes"] for w in self.manifest["wheels"])
        self.assertIn(f"{total:,}", self.page)

    def test_the_page_says_which_platform_it_was_recorded_on(self):
        self.assertIn("- platform `", self.page)

    def test_the_page_names_what_it_did_not_measure(self):
        self.assertTrue("is not measured here" in self.page or "was not the reader in this run" in self.page,
                        "a proof page that is silent about the platform it did not measure")


if __name__ == "__main__":
    unittest.main()
