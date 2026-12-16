"""One action, once: the three states, and the one that costs money."""
from pathlib import Path

import pytest

from continuum_mcp.security.idempotency import Ledger, key_for


def test_the_same_call_twice_returns_the_first_result(tmp_path):
    ledger = Ledger(tmp_path / "idem.jsonl")
    first = ledger.claim("arena_run", {"models": ["a", "b", "c"]})
    assert first["state"] == "new"
    ledger.settle(first["key"], result={"status": "awaiting_approval", "run": "r1"})
    second = ledger.claim("arena_run", {"models": ["a", "b", "c"]})
    assert second["state"] == "done"
    assert second["result"] == {"status": "awaiting_approval", "run": "r1"}


def test_a_retry_while_the_first_is_running_is_refused_with_its_start_time(tmp_path):
    ledger = Ledger(tmp_path / "idem.jsonl")
    first = ledger.claim("model_call", {"prompt": "hello"})
    again = ledger.claim("model_call", {"prompt": "hello"})
    assert again["state"] == "in_flight"
    assert again["started_at"], "the refusal must say when the running call started"


def test_different_arguments_are_different_actions(tmp_path):
    assert key_for("workspace_write", {"path": "a.txt", "content": "x"}) != \
           key_for("workspace_write", {"path": "b.txt", "content": "x"})


def test_argument_order_does_not_make_a_second_action(tmp_path):
    assert key_for("panel_run", {"models": ["a"], "purpose": "p"}) == \
           key_for("panel_run", {"purpose": "p", "models": ["a"]})


def test_the_ledger_survives_a_restart(tmp_path):
    path = tmp_path / "idem.jsonl"
    ledger = Ledger(path)
    first = ledger.claim("chain_run", {"chain": ["a", "b"]})
    ledger.settle(first["key"], result={"ok": True})
    reopened = Ledger(path)
    again = reopened.claim("chain_run", {"chain": ["a", "b"]})
    assert again["state"] == "done" and again["result"] == {"ok": True}


def test_a_crash_mid_action_leaves_it_in_flight_not_repeatable(tmp_path):
    path = tmp_path / "idem.jsonl"
    ledger = Ledger(path)
    ledger.claim("arena_run", {"models": ["a"]})   # started, never settled
    reopened = Ledger(path)
    assert reopened.claim("arena_run", {"models": ["a"]})["state"] == "in_flight"


def test_a_failed_action_can_be_attempted_again(tmp_path):
    ledger = Ledger(tmp_path / "idem.jsonl")
    first = ledger.claim("web_ingest", {"url": "u"})
    ledger.settle(first["key"], error="provider refused")
    assert ledger.claim("web_ingest", {"url": "u"})["state"] == "new"
