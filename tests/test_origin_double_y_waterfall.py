"""A shared camera, two worksheet scales and native Viewer evidence for their paint order."""

import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import chartmodel
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def test_double_y_waterfall_shared_edits_and_native_round_trip(project):
    client, _ = project
    reference = json.loads((FIXTURES / "double-y-waterfall-viewer.json").read_text())

    def upload(name, data):
        return import_origin_page(client, name + ".opju", data)

    def geometry(svg, case):
        root = ET.fromstring(svg)
        order = [
            e.get("id") for e in root.iter() if re.fullmatch(r"axes_0\.fill_\d", e.get("id", ""))
        ]
        assert order == [f"axes_0.fill_{i}" for i in (5, 2, 4, 1, 3, 0)]
        for i, curve in enumerate(reference[case]):
            path = root.find(f".//*[@id='axes_0.lines_{i}']/{{*}}path")
            coords = np.asarray(re.findall(r"[-+.\de]+", path.get("d")), dtype=float).reshape(-1, 2)
            assert len(coords) == curve["count"]
            assert np.linalg.norm(coords[[0, 1, 24, 25, -1]] - curve["vertices"], axis=1).max() < 1

    raw = (FIXTURES / "2YsWaterfall3D.opju").read_bytes()
    asset, original = upload("waterfall", raw)
    chart = original["chart"]
    model = chart["model"]
    host, other = model["axes"]
    assert host["ylim"] == [0, 4000] and other["ylim"] == [0, 150]
    assert other["right_y_of"] == host["id"]
    assert host["depth_projection"]["camera"]["planes"] == [{"fraction": 1, "color": "none"}]
    strokes = [s for s in model["series"] if s["kind"] == "line"]
    assert [s["axes"] for s in strokes] == ["axis"] * 3 + ["right"] * 3
    assert [model["column_metadata"][s["y"]]["parameter"] for s in strokes] == ["1", "2", "3"] * 2
    assert all((s["y"], "parameter") in chartmodel.depth_header_groups(model) for s in strokes)
    assert original["omissions"] == ["axis_format"]
    geometry(_render(client, chart, original["overrides"], file=asset)["svg"], "Imported")
    columns = {k: list(v) for k, v in model["dataset"]["columns"].items()}
    assert [columns[s["y"]][1] for s in strokes[3:]] == [""] * 3
    columns["Book214_E"][26] = 105
    table = worksheet_tsv(columns)
    response = post_origin_binding(client, asset, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    updates = {
        ("axes_0.fill_3", "facecolor"): "#9B4BBA",
        ("axes_0.texts_2", "text"): "Area by decade",
        ("axes_1", "ylim"): [0, 180],
        ("axes_1.yticks", "major_step"): 30,
    }
    patches = [p for p in original["overrides"] if (p["gid"], p["prop"]) not in updates]
    patches.extend(dict(gid=k, prop=p, value=v) for (k, p), v in updates.items())
    hot = _render(client, chart, patches, file=asset)
    response = post_origin_copy(client, asset, original, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    copy, reopened = upload("waterfall-copy", read_origin_copy(saved))
    model = reopened["chart"]["model"]
    assert model["axes"][1]["ylim"] == [0, 180]
    assert model["series"][6]["style"]["facecolor"].upper() == "#9B4BBA"
    assert model["axes"][0]["spatial_titles"][-1]["text"] == "Area by decade"
    assert model["dataset"]["columns"] == columns
    cold = _render(client, reopened["chart"], reopened["overrides"], file=copy)
    assert cold["svg"] == hot["svg"]
    geometry(cold["svg"], "Reopened")


def test_unrecognized_ordinate_never_falls_back_to_the_left_scale():
    from tavotto.engine import opju, originchart, originwrite

    raw = (FIXTURES / "2YsWaterfall3D.opju").read_bytes()
    [(_, _, [start], stop)], _, _ = opju.read_graphs(raw)
    plots = list(opju.plot_headers(raw, start, stop))
    span, _ = opju.plot_settings(raw, plots[3][2], plots[4][1])
    size, begin = opju.varint(raw, span[0])
    packet = bytearray(raw[begin : begin + size])
    originwrite._replace_sparse(packet, 379, b"\x08", allow_resize=True)
    changed = originwrite._assemble(raw, {span: opju.encode_varint(len(packet)) + packet})
    with pytest.raises(opju.OriginFormatError, match="Unsupported spatial ordinate"):
        originchart.import_page(changed, dict(tavotto="t", matplotlib="m", numpy="n"))


@pytest.mark.parametrize(
    "reference",
    json.loads((FIXTURES / "double-y-waterfall-viewer.json").read_text())["RotatedGuides"],
    ids=lambda reference: ",".join(map(str, reference["view"])),
)
def test_rotated_floor_and_horizontal_axis_against_viewer(reference):
    from tavotto.engine import chartprofile, originchart, svgchart

    raw = (FIXTURES / "2YsWaterfall3D.opju").read_bytes()
    source, chart, edits, _ = originchart.import_page(
        raw, dict(tavotto="t", matplotlib="m", numpy="n")
    )
    viewbox = list(map(float, ET.fromstring(source).get("viewBox").split()))
    patches = [
        dict(gid="axes_0", prop=k, value=v)
        for k, v in zip(("azim", "elev", "roll"), reference["view"], strict=True)
    ]
    result = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=viewbox, w_pt=viewbox[2], h_pt=viewbox[3]),
        patches=edits + patches,
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    guide = ET.fromstring(result["fragment"]).find(".//*[@id='axes_0.artists_0']")
    paths = list(guide.iterfind(".//{*}path[@d]"))

    def vertices(path):
        return np.asarray(re.findall(r"[-+.\de]+", path.get("d")), dtype=float).reshape(-1, 2)

    floor = vertices(next(p for p in paths if "fill: #ebebeb" in p.get("style", "")))
    # Polygon winding can change. Compare every native corner to its rendered corner.
    for corner in reference["floor"]:
        assert np.linalg.norm(floor - corner, axis=1).min() < 1
    a, b = np.asarray(reference["tick"])
    marks = [vertices(p) for p in paths if "stroke: #000000" in p.get("style", "")]
    observed = [p for p in marks if len(p) == 2 and np.linalg.norm(p[0] - a) < 1]
    assert any(np.linalg.norm(p[1] - b) < 3 for p in observed)
    title = next(e for e in result["manifest"]["elements"] if e["gid"] == "axes_0.texts_0")
    anchor = np.asarray(title["anchor"]) * viewbox[2:]
    assert np.linalg.norm(anchor - reference["title_center"]) < 2
