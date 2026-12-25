"""The application's own surface: reports, log, settings and diagnosis, read honestly.

Every test here writes its own files in a temporary folder and asserts on what came back. The
point of the file is the two promises the tools make: a secret is never returned, and a setting
that is not on the list is never written - including the setting whose name is a path.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.app_surface import AppSurface, SETTABLE
from continuum_mcp.security.runlog import RunLog


class FakeKeys:
    """The key store's describe(), which is all this surface is allowed to see."""

    def __init__(self, providers=(), protection="dpapi"):
        self.providers = list(providers)
        self.protection = protection

    def describe(self):
        return {"protection": self.protection, "providers": sorted(self.providers)}


def build(tmp_path, *, keys=None, answered=()):
    data = tmp_path / "data"
    (data / "run_log").mkdir(parents=True, exist_ok=True)
    run_log = RunLog(data / "run_log")
    for provider in answered:
        run_log.append({"event": "model_call", "provider": provider, "answered": True, "status": 200})
    surface = AppSurface(key_store=keys or FakeKeys(), run_log=run_log)
    return surface, data, run_log


def settings_with(tmp_path, monkeypatch, **values):
    """A settings object whose data folder is this test's, and whose overrides file is too."""
    from continuum_mcp.config import settings
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data)
    monkeypatch.setattr(settings, "api_session_path", data / "session.json")
    monkeypatch.setattr(settings, "run_log_dir", data / "run_log")
    monkeypatch.setattr(settings, "runs_dir", data / "runs")
    monkeypatch.setattr(settings, "key_store_dir", data / "secrets")
    monkeypatch.setenv("CONTINUUM_SETTINGS_FILE", str(data / "settings.json"))
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    return settings, data


# -- reports --------------------------------------------------------------------------------

def test_an_empty_reports_folder_says_so_in_arabic(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, _log = build(tmp_path)
    out = surface.reports()
    assert out["ok"] is True and out["count"] == 0
    assert out["said"].startswith("مفيش تقارير")


def test_a_report_is_listed_without_its_answer_and_read_with_it(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, data, _log = build(tmp_path)
    folder = data / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "turn-1.json").write_text(json.dumps({
        "title": "أول تقرير", "ts": "2026-12-20T10:00:00", "question": "إيه رأيك في الخطة",
        "answer": "الخطة محتاجة تعديل في منسوب الدور الأرضي"}, ensure_ascii=False), encoding="utf-8")
    (folder / "broken.json").write_text("{ this is not json", encoding="utf-8")

    listing = surface.reports()
    assert listing["count"] == 1 and listing["unreadable"] == ["broken.json"]
    assert listing["reports"][0]["title"] == "أول تقرير"
    assert "answer" not in listing["reports"][0], "the listing carried the whole answer"

    one = surface.report("turn-1")
    assert one["ok"] is True and one["answer"].startswith("الخطة محتاجة")
    assert one["said"].startswith("تقرير")


def test_a_run_record_is_a_report_too(tmp_path, monkeypatch):
    """The panel and the arena write run records; a person calls those reports as well."""
    settings_with(tmp_path, monkeypatch)
    surface, data, _log = build(tmp_path)
    runs = data / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "run-abc.json").write_text(json.dumps({
        "run_id": "run-abc", "created_at": "2026-12-20T11:00:00", "purpose": "سؤال على الساحة",
        "status": "awaiting_approval", "models": ["a", "b"],
        "messages": [{"role": "user", "content": "أي موديل أحسن"}],
        "results": [{"model": "a", "output": "أول جواب"}, {"model": "b", "output": "تاني جواب"}],
        "arena": {"judge": {"winner": "a"}}}, ensure_ascii=False), encoding="utf-8")

    listing = surface.reports()
    assert listing["count"] == 1 and listing["reports"][0]["source"] == "run"
    assert listing["reports"][0]["question"] == "أي موديل أحسن"

    one = surface.report("run-abc")
    assert one["ok"] is True and one["winner"] == "a"
    assert [row["output"] for row in one["answers"]] == ["أول جواب", "تاني جواب"]


def test_a_report_name_cannot_walk_out_of_the_folder(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, _log = build(tmp_path)
    for name in ("../secrets/key", "/etc/passwd", "a/b"):
        out = surface.report(name)
        assert out["ok"] is False and out["said"], name


def test_an_unknown_report_names_what_is_there(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, data, _log = build(tmp_path)
    (data / "reports").mkdir(parents=True, exist_ok=True)
    (data / "reports" / "turn-1.json").write_text(json.dumps({"title": "t", "answer": "a"}), encoding="utf-8")
    out = surface.report("nope")
    assert out["ok"] is False and "turn-1.json" in out["said"]


# -- log ------------------------------------------------------------------------------------

def test_the_log_tail_is_newest_first_and_carries_no_reply_text(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, run_log = build(tmp_path)
    run_log.append({"event": "model_call", "provider": "groq", "status": 200,
                    "text": "a whole reply that must not travel with a log row"})
    run_log.append({"event": "tool_call", "tool": "diag.selfcheck", "ok": True})

    out = surface.log_tail(10)
    assert [row["event"] for row in out["lines"]] == ["tool_call", "model_call"]
    assert "text" not in out["lines"][1], "the reply text travelled with the log row"
    assert out["said"].startswith("آخر 2 سطر")


def test_the_log_search_finds_a_row_by_its_own_words(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, run_log = build(tmp_path)
    run_log.append({"event": "model_call", "provider": "groq", "status": 429})
    run_log.append({"event": "model_call", "provider": "other", "status": 200})

    out = surface.log_search("groq")
    assert out["count"] == 1 and out["lines"][0]["provider"] == "groq"
    assert surface.log_search("nothing-like-this")["count"] == 0


def test_the_engine_log_is_read_from_the_data_folder(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, data, _log = build(tmp_path)
    (data / "engine.err.log").write_text("line one\nline two\n", encoding="utf-8")
    out = surface.log_tail(5, source="engine")
    assert out["source"] == "engine" and [row["line"] for row in out["lines"]] == ["line one", "line two"]


# -- settings -------------------------------------------------------------------------------

def test_no_secret_value_is_ever_returned(tmp_path, monkeypatch):
    from pydantic import SecretStr
    settings, _data = settings_with(tmp_path, monkeypatch, hub_url="https://secret.example/hub")
    monkeypatch.setattr(settings, "aps_client_secret", SecretStr("super-secret-value"))
    surface, _d, _log = build(tmp_path)

    everything = json.dumps(surface.settings_view(), ensure_ascii=False)
    assert "super-secret-value" not in everything
    assert "secret.example" not in everything
    assert surface.settings_view()["protected"] == {"aps_client_secret": "set", "hub_url": "set"}

    one = surface.settings_view("hub_url")
    assert one["protected"] is True and one["value"] is None and one["state"] == "set"


def test_one_setting_is_answered_by_name_and_an_unknown_one_is_named(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _d, _log = build(tmp_path)
    assert surface.settings_view("local_model")["value"]
    missing = surface.settings_view("no_such_setting")
    assert missing["ok"] is False and "known" in missing


def test_a_path_and_a_secret_are_not_on_the_editable_list(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, _log = build(tmp_path)
    for key in ("data_dir", "runs_dir", "hub_url", "aps_client_secret", "allow_file_writes",
                "filesystem_mode", "key_store_dir"):
        assert key not in SETTABLE, f"{key} is editable from a chat message"
        out = surface.set_setting(key, "/tmp/anywhere")
        assert out["ok"] is False and out["said"], key


def test_a_value_outside_its_range_is_refused_in_the_rules_own_words(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch)
    surface, _data, _log = build(tmp_path)
    out = surface.set_setting("code_mode_memory_mb", 5)
    assert out["ok"] is False and "64" in out["said"] and "8192" in out["said"]


def test_a_valid_change_is_written_and_read_back_by_a_fresh_configuration(tmp_path, monkeypatch):
    settings, data = settings_with(tmp_path, monkeypatch)
    surface, _d, _log = build(tmp_path)
    out = surface.set_setting("code_mode_memory_mb", 512)
    assert out["ok"] is True and out["new"] == 512 and Path(out["file"]).is_file()
    assert settings.code_mode_memory_mb == 512, "the running configuration did not change"

    from continuum_mcp.config import Settings
    assert Settings().code_mode_memory_mb == 512, "a restart would not read the change back"


def test_the_environment_still_outranks_the_file_the_app_wrote(tmp_path, monkeypatch):
    """A value the deployment set on purpose is not overruled by a chat message."""
    settings_with(tmp_path, monkeypatch)
    monkeypatch.setenv("CONTINUUM_CODE_MODE_MEMORY_MB", "1024")
    surface, _d, _log = build(tmp_path)
    out = surface.set_setting("code_mode_memory_mb", 512)
    assert out["ok"] is True

    from continuum_mcp.config import Settings
    assert Settings().code_mode_memory_mb == 1024, "the file overruled the environment"


def test_a_hand_edited_settings_file_cannot_stop_the_engine_from_starting(tmp_path, monkeypatch):
    settings, data = settings_with(tmp_path, monkeypatch)
    (data / "settings.json").write_text(json.dumps({
        "code_mode_memory_mb": "not a number",     # does not fit its field
        "no_such_setting": 1,                       # was never declared
        "log_level": "DEBUG"}), encoding="utf-8")
    from continuum_mcp.config import Settings
    fresh = Settings()
    assert fresh.log_level == "DEBUG"
    assert fresh.code_mode_memory_mb == settings.__class__().code_mode_memory_mb


# -- diagnosis ------------------------------------------------------------------------------

def test_with_no_model_at_all_the_diagnosis_says_what_to_do(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=()))
    out = surface.selfcheck()
    assert out["status"] == "fail"
    states = {check["name"]: check["state"] for check in out["checks"]}
    assert states["model"] == "fail"
    assert "ضيف مفتاح" in out["said"] or "نزّل الموديل" in out["said"]


def test_a_key_that_has_answered_is_a_working_model(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=["groq"]), answered=["groq"])
    out = surface.selfcheck()
    model = next(check for check in out["checks"] if check["name"] == "model")
    assert model["state"] == "ok" and "groq" in model["said"]


def test_a_key_with_no_answer_is_reported_as_unproved_not_as_broken(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=["groq"]))
    out = surface.selfcheck()
    model = next(check for check in out["checks"] if check["name"] == "model")
    assert model["state"] == "warn" and "لسه مفيش رد" in model["said"]


def test_plaintext_keys_are_a_warning_not_a_pass(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=["groq"], protection="plaintext"),
                                 answered=["groq"])
    out = surface.selfcheck()
    keys = next(check for check in out["checks"] if check["name"] == "keys")
    assert keys["state"] == "warn" and "من غير تشفير" in keys["said"]


def test_errors_in_the_log_are_counted_and_named(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, run_log = build(tmp_path, keys=FakeKeys(providers=["groq"]), answered=["groq"])
    run_log.append({"event": "model_call_failed", "provider": "groq", "status": 500})
    out = surface.selfcheck()
    log = next(check for check in out["checks"] if check["name"] == "log")
    assert log["state"] == "warn" and "model_call_failed" in log["said"]


def test_every_check_carries_a_sentence_a_person_can_read(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=["groq"]), answered=["groq"])
    out = surface.selfcheck()
    assert out["said"] and len(out["checks"]) >= 8
    for check in out["checks"]:
        assert check["said"].strip(), check["name"]
        assert check["state"] in ("ok", "warn", "fail")
        assert not check["said"].strip().startswith("{"), f"{check['name']} answered with JSON"


# -- the two lines that described another thing (25 December) -------------------------------

def test_the_model_line_names_the_chosen_tier_not_the_configuration_default(tmp_path, monkeypatch):
    """The check read the default and told Amr "0.6B" while the 1.7B was answering.

    Decision under test: the model named is the one this machine chose, so a change of
    choice changes the sentence. The default is what the choice falls back to, not what
    the line reports.
    """
    from continuum_mcp import app_surface as surface_module
    from continuum_mcp.local_runtime import write_choice

    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models",
                  local_model="qwen3-0.6b-q4_k_m")
    (tmp_path / "models").mkdir(parents=True, exist_ok=True)
    write_choice(tmp_path / "models", "qwen3-1.7b-q4_k_m")
    seen = {}

    def fake_rows(models_dir, selected=None, **_kwargs):
        seen["selected"] = selected
        return [{"id": selected,
                 "display": "Qwen3 1.7B" if "1.7" in str(selected) else "Qwen3 0.6B",
                 "downloaded": True}]

    monkeypatch.setattr(surface_module, "model_rows", fake_rows)
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=()))
    out = surface.selfcheck()
    model = next(check for check in out["checks"] if check["name"] == "model")
    assert seen["selected"] == "qwen3-1.7b-q4_k_m"
    assert "1.7B" in model["said"]
    assert "0.6B" not in model["said"]


def test_no_saved_key_is_not_reported_as_a_danger(tmp_path, monkeypatch):
    """A zero and a warning in one sentence contradict each other.

    Decision under test: the plaintext warning belongs to a store that holds a key. With
    nothing saved the line states the zero and stops.
    """
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=(), protection="plaintext-fallback"))
    out = surface.selfcheck()
    keys = next(check for check in out["checks"] if check["name"] == "keys")
    assert keys["state"] == "ok"
    assert "خطر" not in keys["said"]
    assert "مفيش مفتاح محفوظ" in keys["said"]


def test_one_saved_key_in_plaintext_is_still_a_danger(tmp_path, monkeypatch):
    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models")
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=["groq"], protection="plaintext-fallback"))
    out = surface.selfcheck()
    keys = next(check for check in out["checks"] if check["name"] == "keys")
    assert keys["state"] == "warn"
    assert "خطر" in keys["said"] and "1 مفتاح" in keys["said"]


def test_the_chosen_tier_wins_when_every_tier_is_downloaded(tmp_path, monkeypatch):
    """Both files on disk, and the line still named the 0.6B: it took the first row.

    Decision under test: the row named is the chosen one, whatever order the list is in.
    """
    from continuum_mcp import app_surface as surface_module
    from continuum_mcp.local_runtime import write_choice

    settings_with(tmp_path, monkeypatch, local_models_dir=tmp_path / "models",
                  local_model="qwen3-0.6b-q4_k_m")
    (tmp_path / "models").mkdir(parents=True, exist_ok=True)
    write_choice(tmp_path / "models", "qwen3-1.7b-q4_k_m")

    def fake_rows(models_dir, selected=None, **_kwargs):
        return [{"id": "qwen3-0.6b-q4_k_m", "display": "Qwen3 0.6B", "downloaded": True},
                {"id": "qwen3-1.7b-q4_k_m", "display": "Qwen3 1.7B", "downloaded": True}]

    monkeypatch.setattr(surface_module, "model_rows", fake_rows)
    surface, _data, _log = build(tmp_path, keys=FakeKeys(providers=()))
    out = surface.selfcheck()
    model = next(check for check in out["checks"] if check["name"] == "model")
    assert "1.7B" in model["said"] and "0.6B" not in model["said"]
