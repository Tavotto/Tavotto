"""Two Origin layers share one worksheet, with distinct bin, sample and category coordinates."""

import gzip
import json
from functools import partial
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
from tavotto.engine import chartmodel, chartregions, originchart, originworksheet, originwrite
from test_chart_native_api import NUMBER, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _geometry(svg, groups):
    root = ET.fromstring(svg)
    assert sorted(t.text for t in root.findall(".//{*}text")) == sorted(
        [*"ABCD", *(f"{n / 10:.1f}" for n in range(28, 43, 2))]
    )

    def xy(use):
        return [float(use.get(k)) for k in ("x", "y")]

    def points(path):
        return np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(-1, 2)

    def region(gid):
        el = root.find(f".//*[@id='{gid}']")
        use = el.find(".//{*}use")
        return points(el.find(".//{*}path")) + xy(use), use.get("style")

    for i, group in enumerate(groups):
        dots = root.findall(f".//*[@id='axes_0.lines_{4 * i + 3}']//{{*}}use")
        assert np.array([xy(p) for p in dots]) == pytest.approx(
            np.array(group["dots"]) * 0.12, abs=0.115
        )
        assert all(group["dot_ink"] in d.get("style") for d in dots)
        marker = dots[0].get("{http://www.w3.org/1999/xlink}href")[1:]
        glyph = points(root.find(f".//*[@id='{marker}']"))
        assert np.ptp(glyph[:, 1]) == pytest.approx(group["diameter"] * 0.12, abs=0.18)
        box, style = region(f"axes_0.fill_{i}")
        assert group["pen"] in style and group["brush"] in style
        assert np.r_[box.min(0), box.max(0)] == pytest.approx(
            np.array(group["box"]) * 0.12, abs=0.07
        )
        # Native draws the upper whisker, lower whisker and median in that order.
        for j, k in enumerate((2, 1, 0)):
            line = points(root.find(f".//*[@id='axes_0.lines_{4 * i + j}']/{{*}}path"))
            expected = np.array(group["strokes"][k]) * 0.12
            assert line[np.argsort(line.sum(1))] == pytest.approx(
                expected[np.argsort(expected.sum(1))], abs=0.08
            )
        density, style = region(f"axes_1.fill_{i}")
        assert group["curve_ink"] in style
        assert density[[0, -1]] == pytest.approx(np.array(group["endpoints"]) * 0.12, abs=0.09)
        branch = density[1:-1]
        # Viewer rounds both coordinates to its 600-dpi device grid.
        # Measure the distance to the closest segment even on steep slopes.
        ref = np.array(group["contour"]) * 0.12
        begin, delta = branch[:-1], np.diff(branch, axis=0)
        for vertex in ref:
            t = np.clip(
                ((vertex - begin) * delta).sum(1) / np.maximum((delta * delta).sum(1), 1e-18), 0, 1
            )
            assert np.linalg.norm(begin + delta * t[:, None] - vertex, axis=1).min() < 0.1


def test_native_distribution_box_edit_save_and_reopen(project):
    client, _ = project
    oracle = json.loads(
        gzip.decompress((FIXTURES / "distribution-box-viewer.json.gz").read_bytes())
    )

    upload = partial(import_origin_page, client, "Distributions.opju")

    def save(asset, page, chart, patches, rendered):
        response = post_origin_copy(
            client, asset, page, chart=chart, patches=patches, render=rendered
        )
        assert response.status_code == 201, response.get_json()
        copied = response.get_json()
        return upload(read_origin_copy(copied))

    asset, page = upload((FIXTURES / "DistBoxData.opju").read_bytes())
    chart = page["chart"]
    assert len(chart["model"]["series"]) == 24
    _geometry(_render(client, chart, page["overrides"], file=asset)["svg"], oracle["Original"])
    columns = {
        k: v.copy()
        for k, v in chart["model"]["dataset"]["columns"].items()
        if not k.endswith("_seat")
    }
    assert list(map(len, columns.values())) == [87] * 4
    columns["Book1_A"][0] = 3.99
    tsv = worksheet_tsv(columns)
    result = post_origin_binding(client, asset, chart, dataset_text=tsv)
    assert result.status_code == 200, result.get_json()
    chart = result.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_1.fill_1", prop="edgecolor", value="#902A70"),
        dict(gid="axes_0.lines_3", prop="markersize", value=5),
        dict(gid="axes_0.fill_2", prop="edgecolor", value="#149552"),
        dict(gid="axes_0", prop="ylim", value=[-0.2, 4.6]),
    ]
    hot = _render(client, chart, edits, file=asset)
    _geometry(hot["svg"], oracle["Reopened"])
    asset, page = save(asset, page, chart, edits, hot)
    assert page["chart"]["model"]["axes"][1]["ylim"] == pytest.approx([0.1, 4.9])
    _geometry(
        _render(client, page["chart"], page["overrides"], file=asset)["svg"], oracle["Reopened"]
    )
    # A follower's box fill promotes the native group palette without changing its neighbours.
    chart = page["chart"]
    edits = [
        *page["overrides"],
        dict(gid="axes_0.fill_1", prop="facecolor", value="#E3C522"),
        dict(gid="axes_0.lines_15", prop="color", value="#390B81"),
        dict(gid="axes_1.fill_3", prop="linewidth", value=2.4),
        # 偏移联动只由父层带子层。
        dict(gid="axes_0", prop="ylim", value=[-0.1, 4.6]),
    ]
    hot = _render(client, chart, edits, file=asset)
    asset, page = save(asset, page, chart, edits, hot)
    assert page["chart"]["model"]["axes"][0]["ylim"] == pytest.approx([-0.1, 4.6])
    _geometry(
        _render(client, page["chart"], page["overrides"], file=asset)["svg"], oracle["Second"]
    )


def test_pending_box_statistics_keep_the_cached_box_and_the_remaining_raw_dots():
    raw = (FIXTURES / "DistBoxData.opju").read_bytes()
    _, _, cols, _ = originchart.select_page(raw, None)
    changed = originwrite._assemble(
        raw, dict([originworksheet._rewrite_column(raw, cols["Book1_A"], {0: 3.99})])
    )
    _, state, _, _ = originchart.import_page(changed, dict(tavotto="t", matplotlib="m", numpy="n"))
    model = state["model"]
    data = model["dataset"]["columns"]
    series = {s["id"]: s for s in model["series"]}
    dots = series["layer1_plot1_dots"]
    xs, _ = chartmodel.series_coordinates(dots, data)
    assert xs == data["Book1_A"][1:] and len(xs) == 86
    upper = series["layer1_plot1_upper"]
    assert max(chartmodel.series_coordinates(upper, data)[0]) == 3.805
    changed_data = {**data, "Book1_A": [4.01, *xs]}
    assert chartmodel.series_coordinates(dots, changed_data)[0] == changed_data["Book1_A"]
    assert max(chartmodel.series_coordinates(upper, changed_data)[0]) == 4.01
    spec = series["layer2_plot1"]["region"]
    assert chartregions.density_path([3.3, 3.3], spec) == [
        (3.3, 0.99),
        (3.3, 0.99 - spec["width"]),
        (3.3, 0.99),
    ]
