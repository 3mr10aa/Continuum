"""Every base the app can read from the catalogue is a URL or empty.

Four providers cannot have a literal base: the host carries the person's own account. They name
`api_base_template`, and the engine fills it when it loads the table, so no caller ever reads a
template as if it were a URL. That is what these tests hold: the field a request is built from
is a URL or nothing, and the template is where the unfilled thing lives.
"""
import json

from continuum_mcp.http_api import _read_catalogue, _resolved_base, default_providers_path, load_providers


def test_every_base_the_app_reads_is_a_url_or_empty():
    for row in load_providers():
        base = row.get("api_base")
        assert not base or base.startswith(("http://", "https://")), (row.get("id"), base)


def test_a_template_fills_from_the_environment(monkeypatch):
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://gw.example.test")
    row = [r for r in load_providers() if r.get("id") == "neon"][0]
    assert row["api_base"] == "https://gw.example.test/v1"


def test_an_unfilled_template_reads_as_no_endpoint(monkeypatch):
    monkeypatch.delenv("NEON_AI_GATEWAY_BASE_URL", raising=False)
    row = [r for r in _read_catalogue(default_providers_path()) if r.get("id") == "neon"][0]
    assert not row["api_base"], "an unfilled template must not become a host that cannot resolve"
    assert row["api_base_template"], "the template has to stay visible, or nobody can fill it"


def test_no_row_writes_a_template_into_the_url_field():
    raw = json.loads(default_providers_path().read_text(encoding="utf-8"))
    for key, rows in raw.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                assert "${" not in str(row.get("api_base") or ""), (key, row.get("id"))


def test_a_literal_base_wins_over_a_template():
    row = {"id": "x", "api_base": "https://a.example/v1", "api_base_template": "https://${X}/v1"}
    assert _resolved_base(row) == "https://a.example/v1"
