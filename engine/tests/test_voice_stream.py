"""The live line: what it opens, what it refuses, and what it never does.

The decode itself is held by `metro --self-test` (the commit rule, with answers worked out by
hand) and by the measurements in the study. What is held here is the part that talks to a
process: a press opens one engine and only the Arabic one, a bad chunk is refused rather than
written into a dead pipe, a press that is never closed is swept, and a machine without the
engine answers with a code the window can read instead of a stack trace.
"""
from __future__ import annotations

import base64
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from continuum_mcp import config, voice_stream


class _Settings:
    """The settings the module reads, as plain attributes: it is not this file's job to prove
    pydantic."""

    def __init__(self, data_dir: Path, metro: Path):
        self.data_dir = data_dir
        self.voice_metro_path = metro
        self.voice_binary_path = Path("./voice/whisper-cli.exe")
        self.voice_registry_path = None
        self.voice_stream_enabled = True
        self.voice_stream_window_ms = 8000
        self.voice_stream_hop_ms = 800
        self.voice_stream_margin_ms = 800
        self.voice_stream_threads = 1
        self.voice_stream_min_confidence = 0.0


def _tree(root: Path, backend: str = "metro-onnx") -> _Settings:
    """A machine with a model registered, and (optionally) the engine files beside it."""
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "metro_fp16.onnx").write_bytes(b"x" * 4096)
    entries = [{"id": "metro-fp16", "backend": backend, "file": "metro_fp16.onnx",
                "languages": ["ar"]},
               {"id": "en-tiny", "backend": "whisper-ggml", "file": "tiny.bin",
                "languages": ["en"]}]
    (data / "tiny.bin").write_bytes(b"y" * 4096)
    (data / "voice_models.json").write_text(json.dumps({"models": entries}), encoding="utf-8")
    metro = root / "app" / "voice" / "metro"
    metro.mkdir(parents=True, exist_ok=True)
    (metro / "metro.exe").write_bytes(b"MZ")
    (metro / "bpe.vocab").write_text("a\t0\n", encoding="utf-8")
    (metro / "vocab_id_to_piece.tsv").write_text("0\t\n", encoding="utf-8")
    return _Settings(data, metro)


class Opening(unittest.TestCase):
    def test_the_arabic_press_opens_the_metro_engine(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            spawned = mock.MagicMock()
            spawned.poll.return_value = None
            with mock.patch.object(voice_stream.subprocess, "Popen", return_value=spawned) as popen:
                out = voice_stream.open_session(settings, "ar")
                self.assertEqual(out["model"], "metro-fp16")
                self.assertEqual(out["window_ms"], 8000)
                cmd = popen.call_args[0][0]
                self.assertIn("--serve", cmd)
                self.assertIn("--window-ms", cmd)
                self.assertIn("8000", cmd)
                self.assertEqual(cmd[0], str(settings.voice_metro_path / "metro.exe"))
            voice_stream.close_session(settings, out["session"])

    def test_english_is_refused_rather_than_answered_by_the_arabic_engine(self):
        # whisper has no live form: answering English with Metro would be a transcript in the
        # wrong language wearing the right one's name.
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            with self.assertRaises(voice_stream.StreamError) as caught:
                voice_stream.open_session(settings, "en")
            self.assertEqual(caught.exception.code, "no_live_engine")
            self.assertEqual(caught.exception.status, 501)

    def test_a_missing_engine_is_a_code_the_window_can_read(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            (settings.voice_metro_path / "metro.exe").unlink()
            with self.assertRaises(voice_stream.StreamError) as caught:
                voice_stream.open_session(settings, "ar")
            self.assertEqual(caught.exception.code, "backend_not_built")
            self.assertEqual(caught.exception.status, 503)

    def test_switched_off_is_a_refusal_not_a_crash(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            settings.voice_stream_enabled = False
            with self.assertRaises(voice_stream.StreamError) as caught:
                voice_stream.open_session(settings, "ar")
            self.assertEqual(caught.exception.code, "stream_off")


class Settings(unittest.TestCase):
    def test_the_engine_carries_every_knob_the_live_path_reads(self):
        # This module reads its six settings through getattr, so a lane that renames or drops one
        # does not crash anything - it makes the knob stop working, in silence, which is worse.
        # The defaults are the measured ones: 8 s window, 0.8 s hop, 0.8 s margin, one core.
        fields = config.Settings.model_fields
        want = {
            "voice_stream_enabled": True,
            "voice_stream_window_ms": 8000,
            "voice_stream_hop_ms": 800,
            "voice_stream_margin_ms": 800,
            "voice_stream_threads": 1,
            "voice_stream_min_confidence": 0.0,
        }
        for name, value in want.items():
            self.assertIn(name, fields, f"{name} is read by voice_stream.py and missing here")
            self.assertEqual(fields[name].default, value)


class Feeding(unittest.TestCase):
    def _open(self, settings):
        proc = mock.MagicMock()
        proc.poll.return_value = None
        proc.stdin = mock.MagicMock()
        proc.stdout = iter([])
        proc.stderr = mock.MagicMock()
        with mock.patch.object(voice_stream.subprocess, "Popen", return_value=proc):
            out = voice_stream.open_session(settings, "ar")
        return out["session"], proc

    def test_a_chunk_reaches_the_process_and_a_bad_one_is_refused(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            sid, proc = self._open(settings)
            voice_stream.feed_session(settings, sid, base64.b64encode(b"\x01\x02" * 100).decode())
            proc.stdin.write.assert_called_once()
            with self.assertRaises(voice_stream.StreamError) as caught:
                voice_stream.feed_session(settings, sid, "not base64 !!")
            self.assertEqual(caught.exception.code, "bad_audio")
            voice_stream.close_session(settings, sid)

    def test_the_ceiling_drops_audio_instead_of_buffering_it(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            sid, proc = self._open(settings)
            voice_stream._SESSIONS[sid].received = voice_stream.MAX_BUFFER_BYTES
            out = voice_stream.feed_session(settings, sid, base64.b64encode(b"\x00" * 64).decode())
            self.assertEqual(out["seconds"], 60.0)
            proc.stdin.write.assert_not_called()
            voice_stream.close_session(settings, sid)

    def test_an_unknown_session_is_a_404(self):
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            with self.assertRaises(voice_stream.StreamError) as caught:
                voice_stream.feed_session(settings, "nope", base64.b64encode(b"\x00").decode())
            self.assertEqual(caught.exception.status, 404)


class Sweeping(unittest.TestCase):
    def test_a_press_that_was_never_closed_is_killed(self):
        # The failure this prevents: a press ends, the window is closed, and a metro.exe is left
        # holding the model on disk and a core of the machine until the app restarts.
        with TemporaryDirectory() as tmp:
            settings = _tree(Path(tmp))
            proc = mock.MagicMock()
            proc.poll.return_value = None
            proc.stdin = mock.MagicMock()
            proc.stdout = iter([])
            proc.stderr = mock.MagicMock()
            with mock.patch.object(voice_stream.subprocess, "Popen", return_value=proc):
                sid = voice_stream.open_session(settings, "ar")["session"]
            session = voice_stream._SESSIONS[sid]
            session.started = time.monotonic() - voice_stream.SESSION_TTL_SECONDS - 1
            voice_stream.sweep()
            self.assertNotIn(sid, voice_stream._SESSIONS)
            proc.kill.assert_called()


if __name__ == "__main__":
    unittest.main()
