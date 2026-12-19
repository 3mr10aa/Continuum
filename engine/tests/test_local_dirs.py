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
