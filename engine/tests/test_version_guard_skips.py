"""The version guard's skip list has to earn every entry.

A skip with no reason is how a list becomes a storeroom, and a skip whose file no longer carries
what it was skipped for is an exemption nobody needs. Both fail the build through audit_skips(),
which is what main() runs before it scans anything.
"""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check-no-hardcoded-version.py"


def guard():
    spec = importlib.util.spec_from_file_location("version_guard_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_skip_list_earns_itself_on_this_tree():
    g = guard()
    assert g.audit_skips(g.ROOT) == []


def test_a_skip_naming_no_file_fails(tmp_path):
    g = guard()
    problems = g.audit_skips(tmp_path, {"missing.json": ("because", "trips")})
    assert any("no file of that name" in p for p in problems), problems


def test_a_skip_with_no_reason_fails(tmp_path):
    g = guard()
    (tmp_path / "a.json").write_text('{"version": "1.2.3"}\n', encoding="utf-8")  # version-literal: ok
    problems = g.audit_skips(tmp_path, {"a.json": ("", "trips")})
    assert any("no reason" in p for p in problems), problems


def test_a_skip_whose_literal_is_gone_fails(tmp_path):
    g = guard()
    (tmp_path / "a.json").write_text('{"name": "nothing to see"}\n', encoding="utf-8")
    problems = g.audit_skips(tmp_path, {"a.json": ("a component's number", "trips")})
    assert any("carries none" in p for p in problems), problems


def test_a_skip_that_is_now_reachable_fails(tmp_path):
    g = guard()
    (tmp_path / "a.json").write_text('{"name": "x"}\n', encoding="utf-8")
    problems = g.audit_skips(tmp_path, {"a.json": ("the source", "unreachable")})
    assert any("the scan would read" in p for p in problems), problems


def test_a_skip_that_is_still_unreachable_passes(tmp_path):
    g = guard()
    (tmp_path / "a.txt").write_text("1.2.3\n", encoding="utf-8")
    assert g.audit_skips(tmp_path, {"a.txt": ("the source", "unreachable")}) == []


def test_an_unknown_evidence_kind_fails(tmp_path):
    g = guard()
    (tmp_path / "a.json").write_text('{"version": "1.2.3"}\n', encoding="utf-8")  # version-literal: ok
    problems = g.audit_skips(tmp_path, {"a.json": ("because", "maybe")})
    assert any("does not know" in p for p in problems), problems
