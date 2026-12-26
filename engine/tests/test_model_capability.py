"""A model is asked once what it is for, and the answer is kept."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.security import capability as cap  # noqa: E402


class FakeCaller:
    """One answer per model: a chat model replies, a guard raises the engine's own word."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def call(self, **kw):
        self.calls.append((kw["provider"], kw["model"], kw.get("max_tokens")))
        what = self.answers.get(kw["model"], "raise")
        if what == "raise":
            raise RuntimeError("not_a_chat_model: HTTP 400: The model is not a chat model")
        return {"answered": True, "text": "hi"}


def test_a_chat_model_is_recorded_as_chat_and_asked_once():
    with tempfile.TemporaryDirectory() as tmp:
        caller = FakeCaller({"llama-3.3-70b": "ok"})
        first = cap.probe_and_record(tmp, caller, "groq", "llama-3.3-70b", "http://x")
        assert first["kind"] == cap.CHAT
        second = cap.probe_and_record(tmp, caller, "groq", "llama-3.3-70b", "http://x")
        assert second["kind"] == cap.CHAT
        assert len(caller.calls) == 1, "a stored answer must not be asked again"
        assert caller.calls[0][2] == 1, "the probe is one token"


def test_a_guard_model_is_recorded_as_not_chat_with_the_engines_word():
    with tempfile.TemporaryDirectory() as tmp:
        caller = FakeCaller({})
        row = cap.probe_and_record(tmp, caller, "groq", "llama-prompt-guard-2-86m", "http://x")
        assert row["kind"] == cap.NOT_CHAT
        assert "not_a_chat_model" in row["reason"]


def test_the_answer_survives_a_new_process():
    with tempfile.TemporaryDirectory() as tmp:
        cap.probe_and_record(tmp, FakeCaller({"m": "ok"}), "groq", "m", "http://x")
        fresh = cap.load(tmp)  # a new read of the file, not the dict in memory
        assert cap.is_chat(fresh, "groq", "m")
        assert cap.chat_models(tmp, "groq") == ["m"]


def test_recheck_asks_again_and_the_other_provider_is_not_confused_with_it():
    with tempfile.TemporaryDirectory() as tmp:
        caller = FakeCaller({"m": "ok"})
        cap.probe_and_record(tmp, caller, "groq", "m", "http://x")
        cap.probe_and_record(tmp, caller, "groq", "m", "http://x", recheck=True)
        assert len(caller.calls) == 2
        assert cap.chat_models(tmp, "openai") == []


def test_a_not_chat_model_is_not_in_the_chat_list_but_keeps_its_reason():
    with tempfile.TemporaryDirectory() as tmp:
        cap.probe_and_record(tmp, FakeCaller({"guard": "raise"}), "groq", "guard", "http://x")
        assert cap.chat_models(tmp, "groq") == []
        row = cap.answer(cap.load(tmp), "groq", "guard")
        assert row["kind"] == cap.NOT_CHAT and row["reason"]
