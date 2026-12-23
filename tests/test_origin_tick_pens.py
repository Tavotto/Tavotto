"""Ordinary tick groups backed by different generations of native axis records."""

from pathlib import Path

import pytest

from tavotto.engine import originaxisstyle, originchart
from test_chart_native_api import project as native_project

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _read(raw, page):
    (_, _, [layer], stop), *_ = originchart.select_page(raw, page)
    return originaxisstyle.read(raw, layer, stop)


@pytest.mark.parametrize("values", [b"", b"\x80", b"\x01", b"\x00\x00"])
def test_unresolved_short_control_is_not_a_writable_pen(values):
    mask = bytes(15) + b"\x01"
    assert originaxisstyle._compact_edge(b"\x0a\x04", mask, [120], values, 0, 1) is None


def _upload(client, raw, name, page):
    result = client.post(
        "/api/assets/import", query_string={"name": name + ".opju", "page": page}, data=raw
    )
    assert result.status_code == 201, result.json
    panel = result.json["imported_chart"]
    return dict(
        id=result.json["id"],
        chart=panel["chart"],
        chart_source=panel["chart_source"],
        patches=panel["overrides"],
        origin_source=panel["origin_source"],
    )


def _render(client, body):
    response = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert response.status_code == 200, response.json
    return response.json
