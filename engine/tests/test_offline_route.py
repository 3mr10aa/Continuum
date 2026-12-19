"""Offline means local, immediately: no provider is tried and nothing is waited on."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import netcheck
from continuum_mcp.http_api import offline_local_model


class FakeLocal:
    model_id = "qwen3-1.7b-q4_k_m"


class FakeApp:
    def __init__(self, local):
        self.local_runtime = local


class OfflineTests(unittest.TestCase):
    def test_offline_chooses_the_local_model_without_asking_a_provider(self):
        with mock.patch.object(netcheck, "online", return_value=False):
            model = offline_local_model(FakeApp(FakeLocal()), picture=False)
        self.assertIsNotNone(model)
        self.assertEqual(model["provider"], "continuum-local")
        self.assertEqual(model["model"], "qwen3-1.7b-q4_k_m")
        self.assertTrue(model["keyless"])

    def test_online_returns_nothing_so_the_normal_route_runs(self):
        with mock.patch.object(netcheck, "online", return_value=True):
            self.assertIsNone(offline_local_model(FakeApp(FakeLocal()), picture=False))

    def test_a_picture_is_not_sent_to_a_text_only_local_model(self):
        with mock.patch.object(netcheck, "online", return_value=False):
            self.assertIsNone(offline_local_model(FakeApp(FakeLocal()), picture=True))

    def test_no_runtime_means_no_choice_here(self):
        with mock.patch.object(netcheck, "online", return_value=False):
            self.assertIsNone(offline_local_model(FakeApp(None), picture=False))

    def test_the_probe_answers_without_raising_and_caches_its_answer(self):
        netcheck.forget()
        calls = {"n": 0}

        def boom(*_a, **_k):
            calls["n"] += 1
            raise OSError("no dns")

        with mock.patch("socket.create_connection", side_effect=boom):
            self.assertFalse(netcheck.online())
            self.assertFalse(netcheck.online())   # cached: the probe ran once
        self.assertEqual(calls["n"], 1)
        netcheck.forget()


if __name__ == "__main__":
    unittest.main()
