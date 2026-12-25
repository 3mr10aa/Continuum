"""Where the local model's folders are, without the process's working directory deciding it.

A relative default is resolved against whatever directory the engine is started in, and the
launcher chooses that. On a machine where it chose somewhere else, a 1.03 GB file sitting in
%LOCALAPPDATA%\\Continuum\\data\\models read as absent - the weights were there and the app could
not see them. These tests pin the resolution order and nothing about moving files.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.config import (DEFAULT_LLAMA_DIR, DEFAULT_MODELS_DIR, app_data_dir,
                                  resolve_local_dir)


class ResolveTests(unittest.TestCase):
    def test_an_explicit_setting_wins_over_the_app_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "elsewhere"
            explicit.mkdir()
            with mock.patch.dict(os.environ, {"CONTINUUM_DATA_DIR": tmp}):
                self.assertEqual(resolve_local_dir(explicit, default=DEFAULT_MODELS_DIR,
                                                   name="models"), explicit)

    def test_the_apps_own_folder_is_used_when_it_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            (models / "Qwen3-1.7B-Q4_K_M.gguf").write_bytes(b"\0" * 16)
            with mock.patch.dict(os.environ, {"CONTINUUM_DATA_DIR": tmp}):
                resolved = resolve_local_dir(DEFAULT_MODELS_DIR, default=DEFAULT_MODELS_DIR,
                                             name="models")
            self.assertEqual(resolved, models)
            self.assertTrue((resolved / "Qwen3-1.7B-Q4_K_M.gguf").exists())

    def test_the_relative_default_stays_when_the_app_folder_is_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"CONTINUUM_DATA_DIR": str(Path(tmp) / "nothing")}):
                self.assertEqual(resolve_local_dir(DEFAULT_MODELS_DIR, default=DEFAULT_MODELS_DIR,
                                                   name="models"), DEFAULT_MODELS_DIR)
                self.assertEqual(resolve_local_dir(DEFAULT_LLAMA_DIR, default=DEFAULT_LLAMA_DIR,
                                                   name="llama/b13269"), DEFAULT_LLAMA_DIR)

    def test_the_app_folder_is_absolute_and_named_for_the_product(self):
        with mock.patch.dict(os.environ, {"CONTINUUM_DATA_DIR": ""}):
            folder = app_data_dir()
        self.assertTrue(folder.is_absolute(), folder)
        self.assertIn("ontinuum", str(folder), folder)


if __name__ == "__main__":
    unittest.main()


class PayloadRuntimeTests(unittest.TestCase):
    """The runtime the installer ships is not in the folder a downloaded one goes to.

    The setup writes llama.cpp to {app}\llama\<build>; the engine's own llama_dir is
    {app}\data\llama\<build>. The launcher names the payload's binary through the environment,
    so a normal start finds it - and every other way of starting the engine did not. The three
    states below are the ones that matter: an installed copy that has its runtime, one whose
    install left it behind, and a tree that never had a payload at all.
    """

    def _runtime(self, root: Path):
        from continuum_mcp.local_runtime import LocalRuntime
        from continuum_mcp.local_runtime.manifest import asset_for_this_platform
        models = root / "data" / "models"
        models.mkdir(parents=True, exist_ok=True)
        return LocalRuntime(models_dir=models, llama_dir=root / "data" / "llama" / "b13269",
                            model="qwen3-1.7b-q4_k_m", allow_download=False), asset_for_this_platform()

    def test_the_payload_binary_is_found_without_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime, asset = self._runtime(root)
            if asset is None:
                self.skipTest("no pinned llama.cpp asset for this platform")
            payload = root / "llama" / "b13269"
            payload.mkdir(parents=True)
            (payload / asset["binary"]).write_bytes(b"stub")
            with mock.patch.dict(os.environ, {"CONTINUUM_LOCAL_LLAMA_BINARY": ""}):
                self.assertEqual(Path(runtime.binary_path), payload / asset["binary"])

    def test_a_missing_runtime_in_an_installed_copy_says_the_install_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime, asset = self._runtime(root)
            if asset is None:
                self.skipTest("no pinned llama.cpp asset for this platform")
            # the installer's folder exists - so this is an installed copy - and the binary is gone
            (root / "llama" / "b13269").mkdir(parents=True)
            status = runtime.prepare(wait=True)
            self.assertEqual(status["state"], "failed")
            self.assertIn("التركيب ناقص", status["error"])
            self.assertIn(asset["binary"], status["error"])

    def _runtime_elsewhere(self, root: Path, install: Path):
        """A runtime whose models folder is not under the install, which is the case that was
        blind: the payload used to be found only by walking up from the models folder."""
        from continuum_mcp.local_runtime import LocalRuntime
        models = root / "moved" / "models"
        models.mkdir(parents=True, exist_ok=True)
        return LocalRuntime(models_dir=models, llama_dir=root / "moved" / "llama" / "b13269",
                            model="qwen3-1.7b-q4_k_m", allow_download=False, install_root=install)

    def test_a_moved_models_folder_still_finds_the_runtime_the_install_shipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "app"
            payload = install / "llama" / "b13269"
            payload.mkdir(parents=True)
            (payload / "llama-server").write_bytes(b"stub")
            runtime = self._runtime_elsewhere(root, install)
            with mock.patch("continuum_mcp.local_runtime.server.asset_for_this_platform",
                            return_value={"binary": "llama-server"}):
                # the place derived from the models folder is somewhere else, and empty
                self.assertNotEqual(runtime.payload_dir(), payload)
                self.assertFalse(runtime.payload_dir().exists())
                self.assertEqual(Path(runtime.binary_path), payload / "llama-server")

    def test_a_moved_models_folder_with_no_installed_runtime_says_the_install_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "app"
            (install / "llama" / "b13269").mkdir(parents=True)
            runtime = self._runtime_elsewhere(root, install)
            with mock.patch("continuum_mcp.local_runtime.server.asset_for_this_platform",
                            return_value={"binary": "llama-server"}):
                status = runtime.prepare(wait=True)
            self.assertEqual(status["state"], "failed")
            self.assertIn("التركيب ناقص", status["error"])
            self.assertIn("llama-server", status["error"])
            self.assertIn(str(install / "llama" / "b13269"), status["error"])

    def test_a_tree_with_no_payload_keeps_the_download_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime, asset = self._runtime(root)
            if asset is None:
                self.skipTest("no pinned llama.cpp asset for this platform")
            status = runtime.prepare(wait=True)
            self.assertEqual(status["state"], "failed")
            self.assertIn("downloads are turned off", status["error"])


class ContextLadderTest(unittest.TestCase):
    """The manifest's context is a ceiling; the machine decides the number that starts.

    On 25 December the 1.7B was pinned at 8192 on a 1,992 MiB machine, llama-server
    aborted with "failed to fit model into system memory", and the chat showed an
    internal connection error. The ladder is the decision: try the ceiling, then step
    down, and record the number that actually started.
    """

    def _runtime(self, context):
        from pathlib import Path
        from continuum_mcp.local_runtime import LocalRuntime
        return LocalRuntime(model="qwen3-1.7b-q4_k_m", models_dir=Path("/tmp/none-models"),
                            llama_dir=Path("/tmp/none-llama"), binary="", threads=0,
                            context=context, gpu_layers=0, allow_download=False,
                            start_timeout=1, idle_seconds=0, runlog=None)

    def test_the_ceiling_is_tried_first_and_the_floor_is_last(self):
        self.assertEqual(self._runtime(8192)._context_ladder(), [8192, 4096, 2048])

    def test_a_small_ceiling_is_not_raised(self):
        self.assertEqual(self._runtime(2048)._context_ladder(), [2048])

    def test_a_ceiling_below_the_floor_does_not_invent_a_bigger_one(self):
        self.assertEqual(self._runtime(1024)._context_ladder(), [1024])
