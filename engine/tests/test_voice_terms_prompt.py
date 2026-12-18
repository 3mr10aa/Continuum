"""The vocabulary reaches the decoder, which it did not before.

The list lives in terms.py, the Settings screen edits it, and /v1/terms serves it - but the
transcriber never passed it on, so adding a term changed a count and nothing else. These tests
hold the wiring: the whisper command line carries the list, the list is the one the person
edited, and a long list is capped at a comma rather than mid-term.
"""
from __future__ import annotations

import base64
import io
import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from continuum_mcp import terms, voice


def _wav(seconds: float = 0.2, rate: int = 16000) -> bytes:
    frames = int(seconds * rate)
    data = b"\x00\x00" * frames
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(data))
    return header + data


class TermsPromptTests(unittest.TestCase):
    def test_the_prompt_is_the_persons_list(self):
        with TemporaryDirectory() as tmp:
            store = Path(tmp) / "terms.json"
            store.write_text(json.dumps({"terms": ["Zyzzyva valve"]}), encoding="utf-8")
            with mock.patch.dict("os.environ", {"CONTINUUM_TERMS_PATH": str(store)}):
                prompt = voice.terms_prompt()
        self.assertIn("Zyzzyva valve", prompt, "a term the person added is not in the prompt")
        self.assertIn("Revit", prompt, "the built-in engineering list is not in the prompt")

    def test_a_long_list_is_capped_at_a_comma(self):
        many = [f"term{i}" for i in range(400)]
        with mock.patch.object(terms, "transcription_prompt", return_value=", ".join(many)):
            prompt = voice.terms_prompt()
        self.assertLessEqual(len(prompt), voice.TERMS_PROMPT_LIMIT)
        self.assertFalse(prompt.endswith("ter"), f"the cap cut a term in half: {prompt[-20:]!r}")
        self.assertTrue(prompt.split(", ")[-1].startswith("term"))

    def test_the_whisper_command_carries_it(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            out = Path(cmd[cmd.index("-of") + 1]).with_suffix(".txt")
            out.write_text("hello\n", encoding="utf-8")

            class Done:
                returncode = 0
                stderr = b""

            return Done()

        with TemporaryDirectory() as tmp:
            binary = Path(tmp) / "whisper-cli"
            binary.write_bytes(b"")
            model = Path(tmp) / "ggml-tiny.en.bin"
            model.write_bytes(b"")
            settings = mock.Mock()
            settings.data_dir = Path(tmp)
            settings.voice_metro_path = Path(tmp)
            with mock.patch.object(voice, "binary_path", return_value=binary), \
                 mock.patch.object(voice, "registry_path", return_value=Path(tmp) / "voice_models.json"), \
                 mock.patch.object(voice, "terms_prompt", return_value="Revit, rebar, MCB"), \
                 mock.patch.object(voice.subprocess, "run", side_effect=fake_run):
                entry = {"id": "tiny.en", "file": "ggml-tiny.en.bin", "backend": "whisper-ggml",
                         "languages": ["en"]}
                text = voice._whisper_ggml(_wav(), entry, "en", settings)
        self.assertEqual(text, "hello")
        cmd = captured["cmd"]
        self.assertIn("--prompt", cmd, "the whisper command line carries no prompt")
        self.assertEqual(cmd[cmd.index("--prompt") + 1], "Revit, rebar, MCB")
        self.assertNotIn("-p", cmd, "-p is whisper's processor count, not its prompt")


if __name__ == "__main__":
    unittest.main()
