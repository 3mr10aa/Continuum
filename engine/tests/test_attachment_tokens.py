"""What a turn costs the model it goes to, measured rather than estimated.

Two facts are locked here.

1. A model that states it takes images pays exactly what it paid before the vision work:
   the payload built for it is byte for byte the one it was given before. That is the first
   test, because the change this file arrived with is about the models that CANNOT see, and
   nothing about it may move a byte for the ones that can. The strings in `GOLDEN` were
   produced by `29edfd47^` - the code before that work - through `git archive`, not by hand.

2. A model that states it takes no images is handed the question without the picture, and
   the reply says what was taken out: how many pictures, and the payload in characters
   before and after. Both numbers are read off the payload the request carries.

And one rule with a test of its own: silence is not a refusal. A provider that says nothing
about a model's inputs has not said it cannot see, so nothing is taken away from it.
"""
from __future__ import annotations

import base64
import json

from continuum_mcp.http_api import _with_attachments, attachments_cost, carries_image

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 200).decode()
PNG2 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"1" * 300).decode()

IMAGE = {"name": "shot.png", "kind": "image", "mime": "image/png", "data_b64": PNG}
IMAGE2 = {"name": "b.png", "kind": "image", "mime": "image/png", "data_b64": PNG2}
TEXT_FILE = {"name": "notes.txt", "kind": "text", "text": "\u0633\u0637\u0631\n\u0633\u0637\u0631\u064a\u0646"}

INLINE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}

CASES = {
    "image_only": ([{"role": "user", "content": "\u0634\u0648\u0641"}], [dict(IMAGE)]),
    "two_images": ([{"role": "user", "content": "\u0642\u0627\u0631\u0646"}], [dict(IMAGE), dict(IMAGE2)]),
    "text_only": ([{"role": "user", "content": "\u0644\u062e\u0651\u0635"}], [dict(TEXT_FILE)]),
    "image_and_text": ([{"role": "user", "content": "\u0642\u0627\u0631\u0646"}], [dict(IMAGE),
                                                                          {"name": "notes.txt", "kind": "text", "text": "abc"}]),
    "inline_image": ([{"role": "user", "content": [{"type": "text", "text": "hi"}, dict(INLINE)]}], []),
    "no_attachments": ([{"role": "user", "content": "\u0633\u0624\u0627\u0644"}], []),
}

# The payload each case produced on the code before the vision work (29edfd47^).
GOLDEN = {
    "image_only": "[{\"content\": [{\"text\": \"\u0634\u0648\u0641\", \"type\": \"text\"}, {\"image_url\": {\"url\": \"data:image/png;base64,iVBORw0KGgowMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMA==\"}, \"type\": \"image_url\"}], \"role\": \"user\"}]",
    "two_images": "[{\"content\": [{\"text\": \"\u0642\u0627\u0631\u0646\", \"type\": \"text\"}, {\"image_url\": {\"url\": \"data:image/png;base64,iVBORw0KGgowMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMA==\"}, \"type\": \"image_url\"}, {\"image_url\": {\"url\": \"data:image/png;base64,iVBORw0KGgoxMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTE=\"}, \"type\": \"image_url\"}], \"role\": \"user\"}]",
    "text_only": "[{\"content\": [{\"text\": \"\u0644\u062e\u0651\u0635\", \"type\": \"text\"}, {\"text\": \"[attachment: notes.txt]\\n\u0633\u0637\u0631\\n\u0633\u0637\u0631\u064a\u0646\", \"type\": \"text\"}], \"role\": \"user\"}]",
    "image_and_text": "[{\"content\": [{\"text\": \"\u0642\u0627\u0631\u0646\", \"type\": \"text\"}, {\"image_url\": {\"url\": \"data:image/png;base64,iVBORw0KGgowMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMA==\"}, \"type\": \"image_url\"}, {\"text\": \"[attachment: notes.txt]\\nabc\", \"type\": \"text\"}], \"role\": \"user\"}]",
    "inline_image": "[{\"content\": [{\"text\": \"hi\", \"type\": \"text\"}, {\"image_url\": {\"url\": \"data:image/png;base64,AAA\"}, \"type\": \"image_url\"}], \"role\": \"user\"}]",
    "no_attachments": "[{\"content\": \"\u0633\u0624\u0627\u0644\", \"role\": \"user\"}]",
}


def _built(messages, attachments, vision=True):
    out, set_aside = _with_attachments([dict(m) for m in messages], [dict(a) for a in attachments],
                                       vision=vision)
    return out, set_aside


def test_vision_payload_is_byte_identical():
    """The first test: a model that can see pays exactly what it paid before."""
    for name, (messages, attachments) in CASES.items():
        out, _set_aside = _built(messages, attachments, vision=True)
        payload = json.dumps(out, ensure_ascii=False, sort_keys=True)
        assert payload == GOLDEN[name], f"{name}: the payload changed by {len(payload) - len(GOLDEN[name])} characters"


def test_vision_payload_is_byte_identical_when_the_provider_says_nothing():
    for name, (messages, attachments) in CASES.items():
        out, _set_aside = _built(messages, attachments, vision=None)
        assert json.dumps(out, ensure_ascii=False, sort_keys=True) == GOLDEN[name], name


def test_carries_image_reads_an_attachment():
    """The shape the app sends: shell-slint/src/lib.rs puts every upload in `attachments`."""
    body = {"message": "look at this", "attachments": [dict(IMAGE)]}
    assert carries_image(body) is True


def test_carries_image_reads_an_inline_part():
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}, dict(INLINE)]}]}
    assert carries_image(body) is True


def test_carries_image_reads_both_and_counts_one():
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}, dict(INLINE)]}],
            "attachments": [dict(IMAGE)]}
    assert carries_image(body) is True
    out, set_aside = _built(body["messages"], body["attachments"], vision=False)
    cost = attachments_cost(body["messages"], out, set_aside)
    # One picture was taken out - the attachment. The inline one was never this path's to
    # remove, so it is not counted, and the count cannot be two.
    assert cost["parts_removed"] == 1


def test_no_vision_leaves_the_picture_out_and_says_what_it_cost():
    messages = [{"role": "user", "content": "look at this"}]
    out, set_aside = _built(messages, [dict(IMAGE)], vision=False)
    cost = attachments_cost(messages, out, set_aside)
    assert cost["parts_removed"] == 1
    assert [a["reason"] for a in set_aside] == ["model_cannot_see_images"]
    # The picture was never built into the payload, so it never grew: the same request,
    # without the bytes the model could not read.
    assert cost["chars_after"] == cost["chars_before"]


def test_silence_is_not_a_refusal():
    messages = [{"role": "user", "content": "look at this"}]
    out, set_aside = _built(messages, [dict(IMAGE)], vision=None)
    cost = attachments_cost(messages, out, set_aside)
    assert cost["parts_removed"] == 0
    assert set_aside == []
    assert cost["chars_after"] > cost["chars_before"]
