"""The instructions a chat model is handed: who it is, what it can do, how it opens.

The defect these tests hold shut: the chat route sent the formatting contract and nothing else,
so a model answered a greeting with "I am a cloud model, how can I help you inside Continuum" -
a true description of the one line it had been given.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import chat_instructions as ci  # noqa: E402
from continuum_mcp.instructions import FORMATTING_CONTRACT, GROUPS  # noqa: E402


def test_the_model_is_told_what_it_is_and_that_it_is_not_a_cloud_model():
    blocks = ci.chat_system_messages(version="0.4.12")
    text = "\n".join(blocks)
    assert "Continuum" in text
    assert "0.4.12" in text
    assert "not a cloud model" in text
    assert "يا بشمهندس" in text


def test_the_opening_is_the_shape_he_asked_for_not_a_paragraph():
    blocks = ci.chat_system_messages(version="1")
    text = "\n".join(blocks)
    # His own sentence, from 21:52 EET 21 December.
    assert ci.OPENING_EXAMPLE in text
    assert "1) … 2) … 3) …" in text
    assert "never answer a greeting with a paragraph about what you are" in text


def test_the_capabilities_are_the_registry_groups_and_follow_a_new_one():
    grown = dict(GROUPS)
    grown["quantities"] = "take off quantities from a model"
    text = "\n".join(ci.chat_system_messages(version="1", groups=grown))
    assert "- quantities: take off quantities from a model" in text
    # Every group the MCP instructions carry is here too: one table, two surfaces.
    for name, description in GROUPS.items():
        assert f"- {name}: {description}" in text


def test_no_block_is_ever_sent_empty():
    blocks = ci.chat_system_messages(version="1", memory="", project="")
    assert blocks and all(b.strip() for b in blocks)
    assert not any("The block below" in b for b in blocks), "the memory rule arrived with no memory"


def test_the_memory_rule_arrives_only_with_memory_and_carries_it():
    blocks = ci.chat_system_messages(version="1", memory="[1] 21:04 — he asked: ارسم الدور التاني")
    joined = "\n".join(blocks)
    assert "The block below is what earlier turns" in joined
    assert "ارسم الدور التاني" in joined


def test_the_turn_leaves_a_record_for_the_next_model():
    joined = "\n".join(ci.chat_system_messages(version="1"))
    assert "the next model in this conversation reads it" in joined
    assert "must not redo" in joined


def test_the_local_model_gets_one_arabic_line_and_not_the_english_contract():
    blocks = ci.chat_system_messages(version="1", local=True)
    assert len(blocks) == 1
    assert "كونتينيوم" in blocks[0]
    assert FORMATTING_CONTRACT not in blocks[0]


def test_the_formatting_contract_is_still_one_string_shared_by_both_surfaces():
    assert ci.contract() is FORMATTING_CONTRACT
