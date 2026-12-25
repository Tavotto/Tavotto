"""A 3D page whose axis record cannot be read is refused, never drawn without its axes."""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import opju, originspatialtitles
from test_chart_native_api import project as _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
project = _native_project


@pytest.mark.parametrize(
    ("name", "page"),
    [("3DHistogram", "Graph1"), ("GL3DFloatBar", "Graph1"), ("3DMap", "Graph1")],
)
def test_an_unread_axis_record_refuses_the_page(project, monkeypatch, name, page):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    url = f"/api/assets/import?name=a.opju&page={page}"
    assert client.post(url, data=raw).status_code == 201

    def unread(_xml):
        raise opju.OriginFormatError("Invalid Origin 3D axis title theme")

    monkeypatch.setattr(originspatialtitles, "_theme", unread)
    response = client.post(url, data=raw + b"\0")
    assert response.status_code != 201, response.get_json()
    assert response.get_json()["code"] == "origin_import_unsupported"
