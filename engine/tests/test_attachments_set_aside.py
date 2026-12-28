"""A file the engine cannot use must not take the person's question with it."""
from __future__ import annotations

from continuum_mcp.http_api import _with_attachments


def _msg(text: str = "الحيطة فيها نتوء، إيه السبب؟") -> list:
    return [{"role": "user", "content": text}]


def test_an_unsupported_kind_is_set_aside_and_the_message_survives():
    # A drawing is no longer the example of an unsupported kind: it is handed to the Core page's
    # reader now (tests/test_drawing_attachments.py). A spreadsheet still is.
    messages, set_aside = _with_attachments(
        _msg(), [{"kind": "spreadsheet", "name": "costs.xlsx"}])
    assert len(set_aside) == 1
    assert set_aside[0]["name"] == "costs.xlsx"
    assert set_aside[0]["reason"] == "unsupported_kind"
    # The question is still there, unchanged: that is the whole point.
    assert messages == _msg()
    assert "costs.xlsx" in set_aside[0]["said"]
    assert "chat cannot read" in set_aside[0]["said"]


def test_the_usable_files_still_go_and_the_unusable_one_is_named():
    messages, set_aside = _with_attachments(
        _msg(), [{"kind": "text", "name": "notes.txt", "text": "hello"},
                 {"kind": "dwg", "name": "plan.dwg"}])
    assert [row["name"] for row in set_aside] == ["plan.dwg"]
    content = messages[-1]["content"]
    assert isinstance(content, list)
    assert any(part.get("type") == "text" and "notes.txt" in part.get("text", "") for part in content)


def test_a_broken_image_is_set_aside_with_its_own_reason():
    _messages, set_aside = _with_attachments(
        _msg(), [{"kind": "image", "name": "photo.png", "mime": "image/png"}])
    assert set_aside[0]["reason"] == "unreadable_image"
    assert "photo.png" in set_aside[0]["said"]


def test_nothing_set_aside_when_every_file_is_usable():
    messages, set_aside = _with_attachments(
        _msg(), [{"kind": "text", "name": "a.txt", "text": "x"}])
    assert set_aside == []
    assert isinstance(messages[-1]["content"], list)


def _picture():
    return {"kind": "image", "name": "plan.png", "mime": "image/png", "data_b64": "aGk="}


def test_an_image_for_a_model_that_states_it_takes_no_images_is_not_sent():
    """The provider said the model takes no images, so the picture never leaves the engine.

    Not "sent and dropped": the file is set aside before the request is built, with a sentence
    naming it, and the person's question still goes.
    """
    messages, set_aside = _with_attachments(_msg(), [_picture()], vision=False)
    assert [row["reason"] for row in set_aside] == ["model_cannot_see_images"]
    assert "plan.png" in set_aside[0]["said"]
    assert messages == _msg(), "nothing of the picture reached the message"


def test_the_same_image_is_sent_when_the_model_states_it_takes_images():
    messages, set_aside = _with_attachments(_msg(), [_picture()], vision=True)
    assert set_aside == []
    assert any(part.get("type") == "image_url" for part in messages[-1]["content"])


def test_a_provider_that_states_nothing_is_not_read_as_a_refusal():
    """None is not False: silence about a model's inputs is not a "no"."""
    messages, set_aside = _with_attachments(_msg(), [_picture()], vision=None)
    assert set_aside == []
    assert any(part.get("type") == "image_url" for part in messages[-1]["content"])
