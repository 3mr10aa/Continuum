"""The path sent by the shell is not an empty polygon."""
import json
from pathlib import Path

import pytest

from continuum_mcp import http_api
from continuum_mcp.solid import SolidRefused


def test_the_solid_button_payload_is_the_one_the_server_reads(monkeypatch):
    body = json.loads((Path(__file__).parent / "fixtures" / "solid_button_request.json").read_text())
    model = {"model": {"walls": [{"id": "W1", "height": None}]}}
    seen = []

    def read(path):
        seen.append(path)
        return model

    monkeypatch.setattr(http_api, "read_drawing", read)
    assert http_api.ApiApp.solid(None, body) == {"ok": True, "kind": "drawing", "drawing": model}
    assert seen == [body["path"]]


def test_explicit_polygon_defaults_stay_in_the_polygon_route(monkeypatch):
    monkeypatch.setattr(http_api, "extrude", lambda *args: args)
    ring = [[0, 0], [1, 0], [1, 1]]
    assert http_api.ApiApp.solid(None, {"points": ring}) == (ring, [], 0.0, 3000.0)
    with pytest.raises(SolidRefused) as caught:
        http_api.ApiApp.solid(None, {"path": "a drawing.dxf", "z1": 3000})
    assert caught.value.code == "mixed_solid_input"
