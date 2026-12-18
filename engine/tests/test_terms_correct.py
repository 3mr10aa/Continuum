"""The glossary acts on a transcript, and it leaves ordinary speech alone.

The correction pass lived in shell/tools, under a tree the build no longer ships, so it ran in the
lane's measurement and nowhere a person could reach it. These tests hold the three things that
matter: a mangled term comes back as itself, correct Arabic and ordinary Egyptian are never
rewritten, and the switch turns the pass off so a run can be measured both ways.
"""
from __future__ import annotations

import base64
import struct
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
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
    def test_a_mangled_term_comes_back_as_itself(self):
        text, log = terms_correct.correct_transcript("افتح الاوتووك واعمل رفي")
        self.assertIn("AutoCAD", text)
        self.assertIn("Revit", text)
        self.assertEqual({row["to"] for row in log}, {"AutoCAD", "Revit"})
        self.assertTrue(all(row["rule"] for row in log), "a substitution without its rule")

    def test_a_correct_arabic_term_is_left_as_he_said_it(self):
        # The recogniser wrote these correctly. Rewriting them into English is damage, not repair:
        # it is the defect the 52-case fixture caught eleven times.
        for sentence in ("الخرسانة لسه ما جمدتش", "راجع الكمرة واللبشة", "افتح الاوتوكاد واعمل ريفيت"):
            text, log = terms_correct.correct_transcript(sentence)
            self.assertEqual(text, sentence, f"correct Arabic was rewritten: {sentence}")
            self.assertEqual(log, [], f"a substitution fired on correct Arabic: {log}")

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
             mock.patch.object(voice, "_whisper_ggml", return_value="افتح الاوتووك"):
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
        self.assertEqual(result["text"], "افتح الاوتووك")
        self.assertNotIn("terms_corrected", result)


if __name__ == "__main__":
    unittest.main()

class CorpusGlossaryTests(unittest.TestCase):
    """The glossary built from his civil-engineering corpus, and the rules that keep it safe."""

    def test_the_reference_lexicon_is_loaded_but_does_not_substitute(self):
        terms, exact, phrases = terms_correct.lexicon()
        self.assertGreater(len(terms), 3000, "the reference lexicon is not loaded")
        manglings = [line for line in (terms_correct.DATA / "manglings.tsv")
                     .read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.startswith("#")]
        self.assertEqual(len(exact), len(manglings),
                         "something other than a mangling can still substitute")

    def test_a_corpus_term_is_not_rewritten_into_english(self):
        # Arabic to English is a translation, not a repair. He has not asked for one.
        for sentence in ("لازم نراجع خزان توازن قبل الشغل", "الخرسانة المسلحة والكمرة"):
            text, log = terms_correct.correct_transcript(sentence)
            self.assertEqual(text, sentence)
            self.assertEqual(log, [])

    def test_ordinary_speech_is_still_untouched(self):
        for sentence in ("رحت البيت والتطبيق مش شغال", "عايز اشوف الشغل ده بكره",
                         "النهاردة الجو حر جدا", "هنتقابل الساعة كام"):
            text, log = terms_correct.correct_transcript(sentence)
            self.assertEqual(text, sentence, f"ordinary speech was rewritten: {sentence}")
            self.assertEqual(log, [], f"a substitution fired on ordinary speech: {log}")


class MalformedRowTests(unittest.TestCase):
    """A row missing a column once made the confidence "high" a key that rewrote it to "proctor".

    The loader refuses the row and names it, and every good row still applies. A silent skip is
    the defect: it fails on the exact path the person is using and says nothing.
    """

    def test_a_malformed_row_is_named_and_the_rest_still_applies(self):
        with TemporaryDirectory() as tmp:
            mixed = Path(tmp) / "mixed-terms.tsv"
            mixed.write_text(
                "T1\tproctor\tlatin\ttest\tبروكتور;اختبار الدمك\thigh\n"
                "T2\tconcrete\tlatin\ttest\tخرسانه مسلحه\thigh\n"
                "T3\tbroken\tlatin\tno confidence column\n",
                encoding="utf-8")
            terms_correct.SKIPPED.clear()
            terms, exact, phrases = terms_correct.load(str(mixed))
            fixed, subs = terms_correct.correct("خرسانه مسلحه في الموقع", exact, phrases)
            skipped = list(terms_correct.SKIPPED)
            terms_correct.SKIPPED.clear()
        self.assertIn("T3", " ".join(skipped), f"the malformed row was not named: {skipped}")
        self.assertEqual(len(terms), 2, "a malformed row was loaded anyway")
        self.assertNotIn("high", exact, "the malformed row's confidence became a key again")
        self.assertIn("concrete", fixed, "the rest of the lexicon stopped applying")
        self.assertEqual(subs[0]["rule"], "phrase")

class ManglingTests(unittest.TestCase):
    """What the recogniser said when it meant a term, and the provenance every row carries."""

    def test_a_mangling_is_an_exact_key(self):
        text, log = terms_correct.correct_transcript("النهارده هنشتغل على رفي وعلى أوتووك")
        self.assertIn("Revit", text)
        self.assertIn("AutoCAD", text)
        self.assertEqual([row["rule"] for row in log], ["exact", "exact"])

    def test_ordinary_arabic_is_still_untouched_with_the_manglings_loaded(self):
        for sentence in ("رحت البيت والتطبيق مش شغال", "عايز اشوف الشغل ده بكره"):
            text, log = terms_correct.correct_transcript(sentence)
            self.assertEqual(text, sentence)
            self.assertEqual(log, [])

    def test_every_mangling_row_carries_its_clip_and_its_evidence(self):
        path = terms_correct.DATA / "manglings.tsv"
        rows = [line for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.startswith("#")]
        self.assertGreater(len(rows), 0)
        for line in rows:
            fields = line.split("\t")
            self.assertEqual(len(fields), 5, f"a row without its provenance: {line}")
            self.assertTrue(fields[2].strip(), f"no clip on: {line}")
            self.assertTrue(fields[3].strip(), f"no evidence on: {line}")

