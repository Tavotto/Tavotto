"""Group membership, subtotal baselines and editable palette slots in native bridge charts."""

import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from tavotto.engine import opju, originaxisstyle, originbridge
from test_chart_native_api import project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _upload(client, raw):
    response = client.post("/api/assets/import?name=bridge.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    data = response.get_json()
    return data["id"], data["imported_chart"]


def _compare(svg, case):
    reference = json.loads((FIXTURES / "bridge-viewer.json").read_text())[case]
    root = ET.fromstring(svg)
    assert root.get("viewBox") == "0 0 493.2 249.48"
    ns = {"s": "http://www.w3.org/2000/svg"}

    def bounds(path):
        xy = np.array(
            [float(n) for n in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", path.get("d"))]
        ).reshape(-1, 2)
        return [*xy.min(axis=0), *xy.max(axis=0)]

    for row, (ink, rect) in enumerate(reference["bars"]):
        path = root.find(f".//s:g[@id='axes_0.barseries_0.bar_{row}']/s:path", ns)
        assert path is not None
        assert "fill: #" + ink in path.get("style")
        assert bounds(path) == pytest.approx(np.array(rect) * 0.12, abs=0.061)
    fill, rect = reference["strip"]
    [strip] = [
        p
        for p in root.findall(".//s:path", ns)
        if p.get("style", "").startswith("fill: #" + fill + ";")
    ]
    assert bounds(strip) == pytest.approx(np.array(rect) * 0.12, abs=0.12)
    text = [e.text for e in root.findall(".//s:text", ns)]
    assert [word for word in text if word in reference["xlabels"]] == reference["xlabels"]
    assert [word for word in text if word in reference["panels"]] == reference["panels"]


def test_hidden_text_order_survives_a_change_of_worker_transport(project, monkeypatch):
    from tavotto import app, chartbundle

    client, folder = project
    render = app._chart_scaffold_via_worker
    calls = []

    def sorted_reply(*args, **kwargs):
        response = render(*args, **kwargs)
        response["roles"] = dict(sorted(response["roles"].items()))
        calls.append(True)
        return response

    monkeypatch.setattr(app, "_chart_scaffold_via_worker", sorted_reply)
    file, panel = _upload(client, (FIXTURES / "multiBridge.opju").read_bytes())
    raw = (folder / file).read_bytes()
    bundle = chartbundle.extract_chart(raw)
    root = ET.fromstring(raw)
    root.attrib.pop(chartbundle.BUNDLE_ATTRIBUTE)
    groups = [
        e
        for e in root.iter()
        if e.get("display") == "none" and e.get("id", "").startswith("fig.texts_")
    ]
    ids = [g.get("id") for g in groups]
    assert ids == [f"fig.texts_{i}" for i in range(12)]

    # Older desktop SVGs placed note10 immediately after note1.
    def archive(order):
        for group, index in zip(groups, order, strict=True):
            group.set("id", ids[index])
        return chartbundle.embed_chart(
            ET.tostring(root),
            bundle.source_svg,
            panel["chart"],
            render_profile=bundle.render_profile,
            overrides=panel["overrides"],
        )

    desktop = [0, 9, 10, 11, *range(1, 9)]
    saved = archive(desktop)
    forged = archive(reversed(range(12)))
    root.set("opacity", "0.5")
    changed = archive(desktop)
    # An archive that fails the first replay is retried once with the
    # path simplification older releases used, on import and again on render.
    for name, data, editable, draws in (
        ("old", saved, True, 1),
        ("order", forged, False, 2),
        ("paint", changed, False, 2),
    ):
        assert chartbundle.extract_chart(data).chart == bundle.chart
        calls.clear()
        response = client.post(f"/api/assets/import?name={name}.svg", data=data)
        assert response.status_code == 201 and len(calls) == draws
        asset = response.get_json()
        assert bool(asset.get("imported_chart")) is editable
        rendered = client.post(
            "/api/engine/render",
            json=dict(
                id=asset["id"],
                chart=bundle.chart,
                patches=bundle.overrides,
                inline_svg=True,
                render_profile=bundle.render_profile,
            ),
        )
        body = rendered.get_json()
        if editable:
            assert asset["imported_chart"]["overrides"] == bundle.overrides
            assert rendered.status_code == 200
            chartbundle.verify_replay(chartbundle.extract_chart(saved), body["svg"].encode())
        else:
            assert rendered.status_code == 422 and body["code"] == "chart_source_mismatch"
        assert len(calls) == 2 * draws


def test_panel_group_requires_matching_worksheet_and_column_references():

    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    [(_, _, [start], stop)], _, records = opju.read_graphs(raw)
    cartesian = originaxisstyle.read(raw, start, stop)
    assert originbridge.panel_column(raw, cartesian, "x", records) == "Book1_B@3"
    records["Book1_B@3"] = records["Book1_A@3"]
    with pytest.raises(opju.OriginFormatError, match="references disagree"):
        originbridge.panel_column(raw, cartesian, "x", records)
