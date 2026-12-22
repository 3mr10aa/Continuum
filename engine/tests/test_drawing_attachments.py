"""A drawing attached to a chat is read, not set aside.

`SET_ASIDE_SAID` said in its own comment that dxf and dwg were "a hand-off to the drawing route
rather than a refusal once that route exists". The route exists; this is the hand-off.

Two things a person sees: the model's counts arrive in the message, and a format this build
cannot read comes back with the reader's own sentence instead of a silence.
"""
from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import _with_attachments

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "continuum_mcp" / "programs" / "autodesk" / "examples" / "sample_plan.dxf"


def attachment(name, data: bytes, kind="drawing"):
    return {"kind": kind, "name": name, "data_b64": base64.b64encode(data).decode("ascii")}


class DrawingAttachmentTests(unittest.TestCase):
    def test_a_dxf_attachment_becomes_the_models_counts(self):
        messages = [{"role": "user", "content": "what is in this plan?"}]
        out, set_aside = _with_attachments(messages, [attachment("plan.dxf", SAMPLE.read_bytes())])
        self.assertEqual(set_aside, [])
        text = out[-1]["content"][-1]["text"]
        # The line the newer attachment path writes: the numbers in the reader's own words, the
        # unit's source named, and the path the file is kept at. The old assertion read
        # "walls=5" from a summary the same change replaced.
        self.assertIn("5 walls", text, text)
        self.assertIn("4 columns", text, text)
        self.assertIn("saved at", text, text)
        self.assertIn("units:", text, text)

    def test_a_dwg_comes_back_with_the_readers_reason(self):
        messages = [{"role": "user", "content": "open this"}]
        out, set_aside = _with_attachments(messages, [attachment("plan.dwg", b"AC1032 not a dxf")])
        self.assertEqual(len(set_aside), 1)
        self.assertEqual(set_aside[0]["reason"], "drawing_read_failed")
        self.assertIn("dwg", set_aside[0]["said"].lower())
        # The message itself still reaches the model: one unreadable file is not a lost question.
        self.assertEqual(out[-1]["content"], messages[-1]["content"])

    def test_a_drawing_with_no_bytes_is_set_aside_by_name(self):
        out, set_aside = _with_attachments([{"role": "user", "content": "x"}],
                                           [{"kind": "drawing", "name": "plan.dxf"}])
        self.assertEqual(set_aside[0]["reason"], "unreadable_drawing")
        self.assertIn("plan.dxf", set_aside[0]["said"])


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
