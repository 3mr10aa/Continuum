"""The glossary acts on a transcript, and it leaves ordinary speech alone.

The correction pass lived in shell/tools, under a tree the build no longer ships, so it ran in the
lane's measurement and nowhere a person could reach it. These tests hold the three things that
matter: a term comes back as itself, ordinary Egyptian is not rewritten, and the switch turns the
pass off so a run can be measured both ways.
"""
from __future__ import annotations

import base64
import struct
import unittest
from unittest import mock

from continuum_mcp import config, terms_correct, voice


def _wav(seconds: float = 0.2, rate: int = 16000) -> bytes:
    frames = int(seconds * rate)
    data = b"\x00\x00" * frames
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(data))
    return header + data


class CorrectionTests(unittest.TestCase):
    def test_a_term_comes_back_as_itself(self):
        text, log = terms_correct.correct_transcript("افتح الاوتوكاد واعمل ريفيت")
        self.assertIn("AutoCAD", text)
        self.assertIn("Revit", text)
        self.assertEqual({row["to"] for row in log}, {"AutoCAD", "Revit"})
        self.assertTrue(all(row["rule"] for row in log), "a substitution without its rule")

    def test_ordinary_egyptian_is_not_rewritten(self):
        for sentence in ("رحت البيت والتطبيق مش شغال", "عايز اشوف الشغل ده بكره"):
            text, log = terms_correct.correct_transcript(sentence)
            self.assertEqual(text, sentence, f"ordinary speech was rewritten: {sentence}")
            self.assertEqual(log, [], f"a substitution fired on ordinary speech: {log}")

    def test_the_switch_turns_it_off(self):
        settings = config.Settings()
        self.assertTrue(voice.terms_correction_enabled(settings), "the pass is off by default")
        settings.voice_terms_correct = False
        self.assertFalse(voice.terms_correction_enabled(settings))
        with mock.patch.dict("os.environ", {"CONTINUUM_TERMS_CORRECT": "0"}):
            self.assertFalse(voice.terms_correction_enabled(config.Settings()),
                             "the environment did not override the setting")
        with mock.patch.dict("os.environ", {"CONTINUUM_TERMS_CORRECT": "1"}):
            settings.voice_terms_correct = False
            self.assertTrue(voice.terms_correction_enabled(settings),
                            "the environment did not override a switched-off setting")


class TranscribeAppliesItTests(unittest.TestCase):
    def _run(self, settings):
        entry = {"id": "tiny.en", "backend": "whisper-ggml", "languages": ["en"]}
        with mock.patch.object(voice, "registry", return_value=[entry]), \
             mock.patch.object(voice, "pick", return_value=entry), \
             mock.patch.object(voice, "_whisper_ggml", return_value="افتح الاوتوكاد"):
            return voice.transcribe(base64.b64encode(_wav()).decode(), "en", settings)

    def test_on_by_default_and_the_substitution_is_reported(self):
        result = self._run(config.Settings())
        self.assertIn("AutoCAD", result["text"])
        self.assertEqual(len(result["terms_corrected"]), 1)
        self.assertEqual(result["terms_corrected"][0]["to"], "AutoCAD")

    def test_off_leaves_the_transcript_as_the_recogniser_said_it(self):
        settings = config.Settings()
        settings.voice_terms_correct = False
        result = self._run(settings)
        self.assertEqual(result["text"], "افتح الاوتوكاد")
        self.assertNotIn("terms_corrected", result)


if __name__ == "__main__":
    unittest.main()
