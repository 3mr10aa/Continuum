"""Sound and film as attachments: carried, kept for the session, and not pretended about.

A video used to reach the engine as `{"kind": "mp4"}` - the extension standing in for the kind -
and come back set aside as an unsupported kind while the chip on screen named the file. The
bytes never travelled. These tests are the two halves of the repair: the bytes arrive and are
kept where a tool can open them, and the model is told nothing has listened to or watched them.

The three refusals stay three sentences: a kind nobody reads, a file over the limit, and a file
whose bytes will not decode send a person to three different places.
"""
from __future__ import annotations

import base64

from continuum_mcp.http_api import MAX_ATTACHMENT_BYTES, _with_attachments


def _msg(text: str = "إيه اللي في الفيديو ده؟") -> list:
    return [{"role": "user", "content": text}]


def _bytes(size: int) -> str:
    return base64.b64encode(b"x" * size).decode()


def test_a_video_is_kept_for_the_session_and_named_in_the_payload():
    messages, set_aside = _with_attachments(
        _msg(), [{"kind": "video", "name": "clip.mp4", "mime": "video/mp4",
                  "data_b64": _bytes(2048)}])
    assert set_aside == []
    content = messages[-1]["content"]
    part = [p for p in content if p.get("type") == "text"][-1]["text"]
    assert "clip.mp4" in part
    assert "2048 bytes" in part
    assert "video/mp4" in part
    # The file is on disk where the payload says it is.
    saved = part.split("saved at ", 1)[1].split(",", 1)[0]
    with open(saved, "rb") as handle:
        assert handle.read() == b"x" * 2048


def test_a_voice_note_is_carried_the_same_way():
    messages, set_aside = _with_attachments(
        _msg(), [{"kind": "audio", "name": "note.m4a", "mime": "audio/mp4",
                  "data_b64": _bytes(512)}])
    assert set_aside == []
    part = [p for p in messages[-1]["content"] if p.get("type") == "text"][-1]["text"]
    assert part.startswith("[sound: note.m4a]")


def test_the_model_is_told_nothing_has_listened_or_watched():
    # The sentence that stops a guess being made in the app's voice: a model with no tool that
    # opened the file must say so rather than describe what is in it.
    messages, _ = _with_attachments(
        _msg(), [{"kind": "video", "name": "clip.mp4", "data_b64": _bytes(64)}])
    part = [p for p in messages[-1]["content"] if p.get("type") == "text"][-1]["text"]
    assert "Nothing has listened to or watched it" in part
    assert "do not describe what is in it" in part


def test_a_file_over_the_limit_says_the_limit_and_the_way_past_it():
    over = MAX_ATTACHMENT_BYTES + 1
    _messages, set_aside = _with_attachments(
        _msg(), [{"kind": "video", "name": "long.mp4", "data_b64": _bytes(over)}])
    assert set_aside[0]["reason"] == "too_large"
    said = set_aside[0]["said"]
    assert "6 MB" in said
    assert "shorter clip" in said or "sound on its own" in said


def test_bytes_that_will_not_decode_have_their_own_sentence():
    _messages, set_aside = _with_attachments(
        _msg(), [{"kind": "audio", "name": "broken.m4a", "data_b64": "not base64 at all!!"}])
    assert set_aside[0]["reason"] == "unreadable_media"
    assert "broken.m4a" in set_aside[0]["said"]


def test_a_kind_nobody_reads_is_still_a_different_sentence():
    # The three refusals must stay three: a spreadsheet is not a large file and not a broken one.
    _messages, set_aside = _with_attachments(_msg(), [{"kind": "spreadsheet", "name": "costs.xlsx"}])
    assert set_aside[0]["reason"] == "unsupported_kind"
    assert "cannot read" in set_aside[0]["said"]
