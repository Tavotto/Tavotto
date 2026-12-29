"""直方图前沿轴线、凹口箱线的均值圆点，对照 Origin 2027 的导出图。"""

import re
from pathlib import Path

import pytest

from tavotto import app
from tavotto.engine import originchart, originreplay
from test_chart_native_api import project as _native_project
from test_origin_plot_visibility import _open, _view

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = {"tavotto": "1", "matplotlib": "3.11.1", "numpy": "2.5.2"}


def _panel(client, name, page):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    return _open(client, raw, "finishing", page)


def test_a_new_import_draws_the_front_axis_over_the_floor_and_an_older_panel_does_not(
    project, monkeypatch
):
    client, _ = project
    mark = "artists_0-front"
    svg = _view(client, _panel(client, "3DHistogram", "Graph1"))["svg"]
    # 压在全部柱体之后画
    assert svg.index(mark) > svg.rindex('id="axes_0.bar')
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former:
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *args, **kwargs: producer(*args, **{**kwargs, "former_looks": ["front_rules"]}),
        )
        panel = _panel(client, "3DHistogram", "Graph1")
        before = _view(client, panel)
    assert mark not in before["svg"]
    reopened = _view(client, panel)
    assert reopened["svg"] == before["svg"]
    copied = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": reopened["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()


def _order(svg, part):
    return svg.index(f'id="axes_0.lines_{part}"')


def test_the_median_line_is_painted_over_the_mean_dot(project, monkeypatch):
    client, _ = project
    panel = _panel(client, "Notch", "Graph1")
    svg = _view(client, panel)["svg"]
    # 三个箱子各自的中位线是 lines_4 / 10 / 16，均值圆点排在最后编号。
    for median, mean in ((4, 18), (10, 19), (16, 20)):
        assert _order(svg, mean) < _order(svg, median)

    producer = originchart.import_view
    with monkeypatch.context() as former:
        former.setattr(
            originchart,
            "import_view",
            lambda *a, **kw: producer(*a, **{**kw, "native_mean_slots": False}),
        )
        older = _panel(client, "Notch", "Graph1")
    before = _view(client, older)
    assert _order(before["svg"], 18) > _order(before["svg"], 4)
    copied = client.post(
        "/api/assets/origin-copy", json={**older, "chart_revision": before["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()


def test_only_an_archive_that_painted_the_mean_last_is_read_that_way():
    raw = (FIXTURES / "Notch.opju").read_bytes()
    new, *_ = originchart.import_page(raw, ENGINE)
    old, chart, *_ = originchart.import_page(raw, ENGINE, native_mean_slots=False)
    assert originreplay.means_painted_last(old)
    assert not originreplay.means_painted_last(new)
    # 只换槽位次序：序列、编号与数据不变。
    current = originchart.import_page(raw, ENGINE)[1]["model"]
    assert current["series"] == chart["model"]["series"]
    assert current["dataset"] == chart["model"]["dataset"]


def _copy(client, panel, view):
    return client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
    )


def test_stacked_column_edges_follow_the_layer_scale(project, monkeypatch):
    client, _ = project
    raw = (FIXTURES / "gStackedCol.opju").read_bytes()

    def widths(**options):
        _, chart, *_ = originchart.import_page(raw, ENGINE, page="Graph2", **options)
        return chart["model"]["series"][0]["style"]["linewidth"]

    # 图层缩放 83%：坐标轴线 1.5 → 1.245，柱框 1.0 → 0.83。
    assert widths() == 0.83
    assert widths(native_column_edge_scale=False) == 1.0

    producer = originchart.import_view
    with monkeypatch.context() as former:
        former.setattr(
            originchart,
            "import_view",
            lambda *a, **kw: producer(*a, **{**kw, "native_column_edge_scale": False}),
        )
        older = _panel(client, "gStackedCol", "Graph2")
    before = _view(client, older)
    copied = _copy(client, older, before)
    assert copied.status_code == 201, copied.get_json()


@pytest.mark.parametrize(("name", "page"), [("ErrorRectangle", "Graph2"), ("ellipse", "Graph1")])
def test_a_region_legend_symbol_has_a_hairline_edge(project, monkeypatch, name, page):
    client, _ = project

    def key_edge(view):
        # 图例框是黑边，色块是图例里唯一的深灰描边。
        legend = view["svg"][view["svg"].index('id="axes_0.legend"') :]
        style = next(s for s in re.findall(r'style="([^"]*)"', legend) if "stroke: #515151" in s)
        # matplotlib 不写默认的 1.0
        width = re.search(r"stroke-width: ([0-9.]+)", style)
        return float(width.group(1)) if width else 1.0

    assert key_edge(_view(client, _panel(client, name, page))) == 0.48
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former:
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *a, **kw: producer(*a, **{**kw, "former_looks": ["region_key_hairline"]}),
        )
        panel = _panel(client, name, page)
        before = _view(client, panel)
    assert key_edge(before) == 1.0
    copied = _copy(client, panel, before)
    assert copied.status_code == 201, copied.get_json()


def test_category_rows_continue_past_the_last_category(project, monkeypatch):
    client, _ = project

    def dashes(panel):
        def count(patches):
            svg = _view(client, {**panel, "patches": patches})["svg"]
            return svg[svg.index('id="tv-grid-y_1"') : svg.index('id="tv-grid-x_2"')]

        extended = [
            *panel["patches"],
            {"gid": "axes_0", "prop": "ylim", "value": [16.5, -1.1]},
        ]
        before, after = (count(p).count("<path ") for p in (panel["patches"], extended))
        return after - before

    # 多出来的那段里只有 -0.5 与 0.5 两条，和 Origin 2027 一样。
    assert dashes(_panel(client, "gpyramid", "Graph2")) == 2
    producer = app._chart_scaffold_via_worker
    monkeypatch.setattr(
        app,
        "_chart_scaffold_via_worker",
        lambda *a, **kw: producer(*a, **{**kw, "former_looks": ["open_category_rows"]}),
    )
    assert dashes(_panel(client, "gpyramid", "Graph2")) == 4


@pytest.mark.parametrize("azim", [-50, -130, 130, 40])
def test_the_axes_drawn_over_the_floor_follow_the_view(project, azim):
    client, _ = project
    panel = _panel(client, "3DHistogram", "Graph1")
    patches = [*panel["patches"], {"gid": "axes_0", "prop": "azim", "value": azim}]
    svg = _view(client, {**panel, "patches": patches})["svg"]
    group = svg[svg.index('id="axes_0.artists_0-front"') :].split("</g>")[0]
    edges = [
        [(float(x0), float(y0)), (float(x1), float(y1))]
        for x0, y0, x1, y1 in re.findall(r'd="M (\S+) (\S+)\s+L (\S+) (\S+)', group)
    ]
    # 正对视线的是底面最低的那个角：压在柱体之上的只有从它出发的两条。
    nearest = max((point for edge in edges for point in edge), key=lambda point: point[1])
    assert len(edges) == 2 and all(nearest in edge for edge in edges)


@pytest.mark.parametrize(
    "ids, last",
    [
        # 组合页：节点号带图层前缀，箱线图可以不在第一层。
        (["layer2_plot1_median", "layer2_plot1_mean"], True),
        (["layer2_plot3_median", "layer2_plot3_mean"], True),
        (["layer1_plot1_mean", "layer1_plot1_median", "layer2_plot1_mean"], False),
        # 别的图层的中位线不与本层的均值配对。
        (["layer1_plot1_median", "layer2_plot1_mean", "layer2_plot1_median"], False),
    ],
)
def test_mean_order_is_read_per_layer_and_box(ids, last):
    svg = "".join(f'<g id="{name}"/>' for name in ids).encode()
    assert originreplay.means_painted_last(svg) is last
