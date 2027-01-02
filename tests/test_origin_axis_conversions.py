"""Origin 自定义联动式：父层端点怎样换算成子层端点（样例与数值来自 Origin 2027 实测）。"""

import re
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import chartregions, originchart, originlayers
from tavotto.engine.chartlogticks import numeric_interval
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _page(name, **options):
    raw = (FIXTURES / name).read_bytes()
    _, chart, edits, omitted = originchart.import_page(raw, ENGINE, page="Graph1", **options)
    return chart["model"]["axes"], {(e["gid"], e["prop"]): e["value"] for e in edits}, omitted


@pytest.mark.parametrize(
    "first, second, expected",
    [
        (b"*", b"*", (1, 0, False, True)),
        (b"X1", b"X2", (1, 0, False, False)),
        (b"X1+0.3", b"X2+.3", (1, 0.3, False, False)),
        (b"X1*2", b"X2*2", (2, 0, False, False)),
        (b"9/5*X1+32", b"9/5*X2+32", (1.8, 32, False, False)),
        (b"(X1-32)/1.8", b"(X2-32)/1.8", (1 / 1.8, -32 / 1.8, False, False)),
        (b"1240/x1", b"1240/x2", (1240, 0, True, False)),
        # 两端不是同一个换算、借用另一端，或不是一次式与倒数：读不准。
        (b"X1*2", b"X2*3", ()),
        (b"X1-X2", b"X1+X2", ()),
        (b"log(X1)", b"log(X2)", ()),
        (b"X1*X1", b"X2*X2", ()),
        (b"1/(X1+1)", b"1/(X2+1)", ()),
        (b"X1/0", b"X2/0", ()),
        (b"X1*0", b"X2*0", ()),
        (b"X1*", b"X2*", ()),
    ],
)
def test_only_linear_and_reciprocal_conversions_are_read(first, second, expected):
    found = originlayers._link_offset({b"X1": first, b"X2": second}, b"X")
    assert found == pytest.approx(expected)


def test_an_unlinked_axis_has_no_conversion():
    assert originlayers._link_offset({b"X2": b"X2*2"}, b"X") is None


@pytest.mark.parametrize(
    "change, expected",
    [
        (dict(factor=1.8, offset=32), [35.6, 46.4]),
        (dict(factor=1000, inverse=True), [125, 500]),
        (dict(factor=-1), [-8, -2]),
        (dict(offset=0.5), [2.5, 8.5]),
    ],
)
def test_the_child_range_follows_the_conversion(change, expected):
    assert chartregions._linked_limits(dict(offset=0) | change, [2, 8]) == pytest.approx(expected)


def test_a_reciprocal_range_cannot_cross_zero():
    with pytest.raises(ValueError, match="exceed the numeric range"):
        chartregions._linked_limits(dict(offset=0, factor=1, inverse=True), [-1, 8])


@pytest.mark.parametrize(
    "first, last, stored, drawn",
    [
        # 最多 20 个间隔；再多就按跨度另选。
        (0, 20, 1, 1),
        (0.5, 20.5, 1, 1),
        (0, 20.5, 1, 2),
        (0, 21, 1, 5),
        (0, 45, 2, 10),
        # 不足一个间隔也另选；差一点满一个间隔仍照用。
        (0, 1.9, 2, 2),
        (0, 3, 2, 2),
        (1, 1.9, 1, 0.1),
        (0.5, 1.5, 2, 0.2),
        # 另选的间隔只看跨度。
        (0, 2, 0.01, 0.2),
        (0, 2.2, 0.01, 0.5),
        (0, 4, 0.01, 0.5),
        (0, 4.5, 0.01, 1),
        (0, 8.5, 0.01, 1),
        (0, 9, 0.01, 2),
        (-37, 42, 0.01, 10),
        (1003, 1007, 0.001, 0.5),
    ],
)
def test_a_ruler_keeps_its_increment_within_the_interval_budget(first, last, stored, drawn):
    assert numeric_interval(last - first, stored, 20, 0.9) == pytest.approx(drawn)


def test_a_sparse_increment_is_kept_without_a_lower_limit():
    assert numeric_interval(1, 2, 20) == 2


def test_an_empty_right_layer_labels_the_right_edge_with_its_own_pens():
    (_, child), edits, omitted = _page("linked/right-scaled.opju")
    assert child["y_axis_side"] == "right"
    marks = child["tick_marks"]
    assert (marks["y_major"]["near"], marks["y_major"]["far"]) == (False, True)
    assert marks["y_major"]["width"] == edits["axes_1", "spine_right_linewidth"] == 2
    assert marks["y_major"]["color"] == "spine"
    # 次刻度长度存成 0：不画。
    assert marks["y_minor"]["length"] == 0
    assert not omitted


@pytest.mark.parametrize(
    "name, xlim, drawn",
    [
        ("top-affine", None, [34, 36, 38, 40]),
        ("top-reciprocal", None, [200, 300, 400, 500, 600, 700, 800, 900, 1000]),
        ("top-dense-ticks", None, [0, 10, 20, 30, 40]),
        # 下轴改成 0–30，上轴跟到 32–86：间隔 2 太密，改为 10。
        ("top-affine", [0, 30], [40, 50, 60, 70, 80]),
    ],
)
def test_the_top_ruler_shows_the_ticks_origin_draws(project, name, xlim, drawn):
    client, _ = project
    raw = (FIXTURES / f"linked/{name}.opju").read_bytes()
    file, panel = import_origin_page(client, "ruler.opju", raw)
    edits = [*panel["overrides"], *([dict(gid="axes_0", prop="xlim", value=xlim)] if xlim else ())]
    view = _render(client, panel["chart"], edits, file=file)
    labels = [
        float(re.search(r"[\d.]+", element["label"])[0])
        for element in view["manifest"]["elements"]
        if ".xticklabels_" in element["gid"] and not element["gid"].startswith("axes_0.")
    ]
    assert labels == drawn


def test_a_former_reading_of_the_second_layer_still_saves(project, monkeypatch):
    client, _ = project
    name = "originlab/2Ys_StackColLine.opju"
    now, former = (_page(name, native_layer_names=on)[0][1]["tick_marks"] for on in (True, False))
    assert now["y_major"]["color"] == "spine" and "color" not in former["y_major"]

    raw = (FIXTURES / name).read_bytes()
    producer = originchart.import_view
    with monkeypatch.context() as older:
        older.setattr(
            originchart,
            "import_view",
            lambda *a, **kw: producer(*a, **{**kw, "native_layer_names": False}),
        )
        file, panel = import_origin_page(client, "older.opju", raw)
    assert "color" not in panel["chart"]["model"]["axes"][1]["tick_marks"]["y_major"]
    edits = [*panel["overrides"], dict(gid="axes_0.ylabel", prop="text", value="Changed")]
    view = _render(client, panel["chart"], edits, file=file)
    copied = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=view)
    assert copied.status_code == 201, copied.get_json()
    assert read_origin_copy(copied.get_json())
